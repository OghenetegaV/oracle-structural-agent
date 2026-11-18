"""Oracle Studio — Foundation Details

Purpose:
    Draws the foundation drawing from the foundation design (oracle.studio.detailing.foundation_design): the layout
    of every footing on the grid (pads, combined footings, the strip footings under the walls, a raft, or pile caps
    with their piles and any ground beams), a plan and section of each type with its bars and the column starters,
    a schedule of the footings and the bar bending schedule. The rules are those of the foundation-detailing skill
    (oracle/studio/skills/foundation-detailing/SKILL.md).

Role in Oracle:
    One of Studio's detail drawings; the footing under each column (its depth) also sets the column starters.

Dependencies:
    oracle.studio.detailing.foundation_design, rules, sheet, bbs.

Consumers:
    oracle.studio.detailing.run, column, tests.

Status:
    Oracle Studio (detailing). The office's own foundation drawing is to come: until then the drawing follows the
    shared conventions of Studio's detail drawings.
"""

from __future__ import annotations

import math

from ezdxf.enums import TextEntityAlignment

from .bbs import draw_schedule, write_csv
from .foundation_design import (Combined, Foundations, Pad, PileCap, Raft, Strip, design_foundations,  # noqa: F401
                                design_pad, pile_spec)
from .rules import Register, callout, lap, up25
from .sheet import PAPER, Drawing, general_notes

KICKER = 50
BLINDING = 50


def design_all_pads(project, results, basis) -> list:
    """Every column's base (what it stands on and how deep): for the column starters."""
    return design_foundations(project, results, basis).pads


def detail_foundations(project, results, basis, out_dir, pads=None, number: str = "S-101", fd=None) -> dict:
    fd = fd if fd is not None else design_foundations(project, results, basis)
    pads = fd.pads
    sys_notes = {
        "pads": "Pad footings under the columns and strip footings under the ground-floor walls"
                + (", with combined footings where pads would crowd one another" if fd.combined else "") + ".",
        "raft": "A raft under the whole building, designed as an inverted flat slab (BS 8110 cl 3.7).",
        "piles": "Piles with pile caps (BS 8110 cl 3.11.4). " + pile_spec(basis) + ".",
    }
    dwg = Drawing("Foundation layout and details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50, notes=general_notes(basis, [
        sys_notes[fd.system],
        f"Footings designed for the STAAD.Pro support reactions and an allowable bearing pressure of {basis.bearing:g} kN/m²; "
        "the engineer is to confirm the bearing pressure on site before concreting.",
        f"Top of footings {basis.foundation_depth:.3f} m below the ground floor. 50 mm C15 blinding under all footings.",
        f"Column starters: {KICKER} mm kicker, laps to BS 8110 Table 3.27 above the kicker; three links in the footing. "
        "The starters and their links are scheduled on the column details (S-301).",
        "Footing details at 1:25.",
    ]))
    reg = Register()
    _layout(dwg, project, fd)
    if fd.system == "pads":
        types: dict = {}
        for p in pads:
            if p.kind == "pad":
                types.setdefault(p.type, []).append(p)
        for t in sorted(types, key=lambda s: int(s[1:])):
            _type_detail(dwg, t, types[t], reg, basis)
        for cf in fd.combined:
            _combined_detail(dwg, cf, reg, basis)
        stypes: dict = {}
        for s in fd.strips:
            stypes.setdefault(s.type, []).append(s)
        for t in sorted(stypes, key=lambda s: int(s[2:])):
            _strip_detail(dwg, t, stypes[t], reg, basis)
    elif fd.system == "raft":
        _raft_detail(dwg, fd.raft, pads, reg, basis)
    else:
        ctypes: dict = {}
        for c in fd.caps:
            ctypes.setdefault(c.type, []).append(c)
        for t in sorted(ctypes, key=lambda s: int(s[2:])):
            _cap_detail(dwg, t, ctypes[t], reg, basis)
    dwg.break_row()
    _type_schedule(dwg, fd)
    draw_schedule(dwg, reg)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Foundation details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Foundation bar schedule.csv")
    notes = list(dict.fromkeys(fd.notes))
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(), "notes": notes,
            "system": fd.system,
            "pads": [{"ref": p.ref, "type": p.type, "kind": p.kind, "B": p.B, "h": p.h, "bars": f"{p.n}Y{p.dia}-{p.spacing}",
                      "gk": round(p.gk), "qk": round(p.qk), "nu": round(p.nu), "p_serv": p.p_serv, "ok": p.ok, "calc": p.calc,
                      "problems": p.problems} for p in pads]}


# --- the layout -------------------------------------------------------------------------------------------------------------

def _layout(dwg, project, fd: Foundations) -> None:
    g = project.grid
    pads = fd.pads
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = 3500.0
    W, H = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    sc = dwg.fit_scale(W, H, (100, 125, 150, 200, 250))
    v = dwg.place(W, H + 16 * sc, sc)                     # the title is written under the view
    v.oy += 16 * sc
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
    if fd.system == "raft":
        r = fd.raft
        v.rect(X(r.x0), Y(r.y0), X(r.x1), Y(r.y1))
        v.text(f"RAFT {r.h} THICK", X((r.x0 + r.x1) / 2), Y(r.y0) + 350, 2.5)
    for s in fd.strips:
        (ax, ay), (bx, by) = s.a, s.b
        hw = s.B / 2
        if s.axis == "x":
            v.rect(X(ax), Y(ay) - hw, X(bx), Y(ay) + hw, "S-DETL-CONC-HIDN")
        else:
            v.rect(X(ax) - hw, Y(ay), X(ax) + hw, Y(by), "S-DETL-CONC-HIDN")
    for k, s in enumerate(fd.strips):
        if k == 0 or fd.strips[k - 1].type != s.type or k % 6 == 0:
            mx, my = (s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2
            v.text(s.type, X(mx) + (0 if s.axis == "x" else s.B / 2 + 80), Y(my) + (s.B / 2 + 80 if s.axis == "x" else 0), 1.8,
                   TextEntityAlignment.BOTTOM_LEFT)
    for cf in fd.combined:
        v.rect(X(cf.x0), Y(cf.y0), X(cf.x1), Y(cf.y1))
        v.text(cf.name, X(cf.x1) + 80, Y(cf.y0) - 80, 2.2, TextEntityAlignment.TOP_LEFT)
    for cp in fd.caps:
        v.rect(X(cp.x0), Y(cp.y0), X(cp.x1), Y(cp.y1))
        for px, py in cp.piles:
            v.circle((X(px), Y(py)), 0.5 * (cp.x1 - cp.x0 if cp.n == 1 else 450) * (1 if cp.n > 1 else 0.6), "S-DETL-CONC-HIDN", fill=False)
        v.text(cp.type, X(cp.x1) + 80, Y(cp.y0) - 80, 2.2, TextEntityAlignment.TOP_LEFT)
    # ground beams tying caps on one or two piles to their nearest neighbours, both ways
    tied = [c for c in fd.caps if c.ties]
    drawn = set()
    for c in tied:
        cx, cy = c.pads[0].x, c.pads[0].y
        for axis in ("x", "y"):
            others = [o for o in fd.caps if o is not c and abs((o.pads[0].y if axis == "x" else o.pads[0].x) - (cy if axis == "x" else cx)) < 50]
            if not others:
                continue
            o = min(others, key=lambda q: abs(q.pads[0].x - cx) + abs(q.pads[0].y - cy))
            key = tuple(sorted((id(c), id(o))))
            if key in drawn:
                continue
            drawn.add(key)
            ox_, oy_ = o.pads[0].x, o.pads[0].y
            for off in (-112.5, 112.5):
                if axis == "x":
                    v.line((X(cx), Y(cy) + off), (X(ox_), Y(oy_) + off), "S-DETL-CONC-HIDN")
                else:
                    v.line((X(cx) + off, Y(cy)), (X(ox_) + off, Y(oy_)), "S-DETL-CONC-HIDN")
            v.text("GB", X((cx + ox_) / 2) + (0 if axis == "x" else 200), Y((cy + oy_) / 2) + (200 if axis == "x" else 0), 1.8)
    for p in pads:
        if p.kind == "pad":
            half = p.B / 2
            v.rect(X(p.x) - half, Y(p.y) - half, X(p.x) + half, Y(p.y) + half)
            v.text(p.type, X(p.x) + half + 80, Y(p.y) - half - 80, 2.2, TextEntityAlignment.TOP_LEFT)
        cb, ch = p.col
        v.rect(X(p.x) - cb / 2, Y(p.y) - ch / 2, X(p.x) + cb / 2, Y(p.y) + ch / 2, "S-DETL-SECT")
    title = {"pads": "FOUNDATION LAYOUT", "raft": "RAFT FOUNDATION LAYOUT", "piles": "PILE CAP LAYOUT"}[fd.system]
    v.title(title, f"SCALE 1:{PAPER * sc} (A3)", W)


# --- pads -------------------------------------------------------------------------------------------------------------------

def _starters(v, p, top, yb, dia, basis, ox, B, h, c):
    """The column on its footing: the kicker, the starters with their feet on the mat, three links."""
    ncol, dcol = p.col_bars
    foot = 200                                   # as the column details (S-301) schedule the starters
    lp = lap(dcol, basis.fcu, compression=True)
    vertical = h - c - 2 * dia + KICKER + lp
    cb, ch = p.col
    col_h = 1200.0
    xc0, xc1 = ox + B / 2 - cb / 2, ox + B / 2 + cb / 2
    v.pline([(xc0, top), (xc0, top + KICKER + col_h), (xc1, top + KICKER + col_h), (xc1, top)])
    v.line((xc0, top + KICKER), (xc1, top + KICKER), "S-DETL-CONC-HIDN")
    for side in (-1, 1):
        xs_ = ox + B / 2 + side * (cb / 2 - basis.cover_column - 8 - dcol / 2)
        y_bar = yb + 2 * dia + dcol / 2
        v.pline([(xs_ - side * foot, y_bar), (xs_, y_bar), (xs_, y_bar + vertical)], "S-DETL-REIN")
    for k in range(3):
        y = top - 100 - k * max((h - 200) / 3, 80)
        v.line((xc0 + basis.cover_column, y), (xc1 - basis.cover_column, y), "S-DETL-LINK")
    v.leader((xc1 - basis.cover_column - 8 - dcol / 2, top + KICKER + lp * 0.6), (ox + B + 450, top + KICKER + col_h * 0.8),
             f"{ncol}Y{dcol} STARTERS: SEE COLUMN DETAILS (S-301)")
    v.leader((xc1 - basis.cover_column - 40, top - 100), (ox + B + 450, top + 350), "3R10 LINKS: SEE COLUMN DETAILS (S-301)")
    v.dim((xc1, top), (xc1, top + KICKER), 150, vertical=True)
    v.dim((xc1, top + KICKER), (xc1, top + KICKER + lp), 400, vertical=True, text=f"LAP {lp}")
    return col_h


def _levels(v, ox, oy, top, B, h, basis):
    fl = -basis.foundation_depth - h / 1000
    v.text(f"TOP OF FOOTING -{basis.foundation_depth:.3f}", ox - 150, top + 60, 2.2, TextEntityAlignment.BOTTOM_RIGHT)
    v.text(f"FOUNDING LEVEL {fl:.3f}", ox - 150, oy + BLINDING - 30, 2.2, TextEntityAlignment.TOP_RIGHT)
    v.text("50 BLINDING", ox + B + 150, oy + BLINDING / 2, 2.0, TextEntityAlignment.MIDDLE_LEFT)


def _type_detail(dwg, t: str, pads: list, reg, basis) -> None:
    p = pads[0]
    c = basis.cover_foundation
    B, h, dia, n, s = p.B, p.h, p.dia, p.n, p.spacing
    member = f"{t} ({len(pads)} no.)"
    straight = B - 2 * c
    bar1 = reg.add(member, dia, "00", {"A": straight}, len(pads), n)
    bar2 = reg.add(member + " ", dia, "00", {"A": straight}, len(pads), n)
    cb, ch = p.col
    # plan
    v = dwg.place(B + 1600, B + 900 + 16 * 25, 25)
    v.oy += 16 * 25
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
    v.title(f"FOOTING TYPE {t}: PLAN", "SCALE 1:50 (A3)", B + 1600)
    # section
    Wd = B + 2200 + 1200 + 3300                          # room for the levels on the left and the labels on the right
    Hd = BLINDING + h + KICKER + 1200 + 1000
    v = dwg.place(Wd, Hd + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 1900.0, 450.0
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + B + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + B, oy + BLINDING), (ox + B, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    yb = oy + BLINDING + c
    v.line((ox + c, yb + dia / 2), (ox + B - c, yb + dia / 2), "S-DETL-REIN")               # B1 in elevation
    for k in range(n):                                                                    # B2 cut, above B1
        v.circle((ox + c + dia / 2 + k * s, yb + dia * 1.5), dia / 2)
    col_h = _starters(v, p, top, yb, dia, basis, ox, B, h, c)
    gl = top + basis.foundation_depth * 1000
    v.line((ox - 500, min(gl, top + KICKER + col_h)), (ox + B + 500, min(gl, top + KICKER + col_h)), "S-DETL-CONC-HIDN")
    v.leader((ox + B * 0.3, yb + dia / 2), (ox + B + 450, oy - 250), callout(n, bar1, s, "B1"))
    v.dim((ox, oy + BLINDING), (ox + B, oy + BLINDING), -380)
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    _levels(v, ox, oy, top, B, h, basis)
    v.title(f"FOOTING TYPE {t}: SECTION", "SCALE 1:50 (A3)", Wd)


# --- combined footings ------------------------------------------------------------------------------------------------------

def _combined_detail(dwg, cf, reg, basis) -> None:
    """A combined footing: its plan with the columns and the bars (bottom both ways, top along between the columns),
    and a section along it."""
    c = basis.cover_foundation
    L, W = (cf.Lx, cf.Ly) if cf.axis == "x" else (cf.Ly, cf.Lx)
    db, sb = cf.bottom
    dtr, st = cf.trans
    n_long = int((W - 2 * c) // sb) + 1
    n_tr = int((L - 2 * c) // st) + 1
    member = cf.name
    b_long = reg.add(member, db, "00", {"A": up25(L - 2 * c)}, 1, n_long)
    b_tr = reg.add(member, dtr, "00", {"A": up25(W - 2 * c)}, 1, n_tr)
    b_top = None
    if cf.top:
        dt, stp = cf.top
        n_top = int((W - 2 * c) // stp) + 1
        b_top = reg.add(member, dt, "00", {"A": up25(L - 2 * c)}, 1, n_top)

    def along(p_):
        return ((p_.x - cf.x0) if cf.axis == "x" else (p_.y - cf.y0)), ((p_.y - cf.y0) if cf.axis == "x" else (p_.x - cf.x0))
    # plan, the long axis across the page
    v = dwg.place(L + 3200, W + 900 + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 300.0, 450.0
    v.rect(ox, oy, ox + L, oy + W)
    for p_ in cf.pads:
        a, b = along(p_)
        cb, ch = (p_.col if cf.axis == "x" else (p_.col[1], p_.col[0]))
        v.rect(ox + a - cb / 2, oy + b - ch / 2, ox + a + cb / 2, oy + b + ch / 2, "S-DETL-SECT")
        v.text(p_.ref, ox + a, oy + b + ch / 2 + 120, 2.0, TextEntityAlignment.BOTTOM_CENTER)
    for k in range(n_long):
        y = oy + c + db / 2 + k * sb
        v.line((ox + c, y), (ox + L - c, y), "S-DETL-REIN")
    for k in range(n_tr):
        x = ox + c + dtr / 2 + k * st
        v.line((x, oy + c), (x, oy + W - c), "S-DETL-REIN")
    v.leader((ox + L - c - 150, oy + c + db / 2 + sb), (ox + L + 250, oy + W * 0.3), callout(n_long, b_long, sb, "B1"))
    v.leader((ox + c + dtr / 2 + st, oy + W - c - 100), (ox + L + 250, oy + W * 0.7), callout(n_tr, b_tr, st, "B2"))
    if b_top is not None:
        v.text(f"T1: {callout(n_top, b_top, stp, 'T1')} (BETWEEN THE COLUMNS)", ox, oy - 250, 2.0, TextEntityAlignment.TOP_LEFT)
    v.dim((ox, oy + W), (ox + L, oy + W), 260)
    v.dim((ox, oy), (ox, oy + W), -260, vertical=True)
    v.title(f"COMBINED FOOTING {cf.name} ({cf.shape.upper()}): PLAN", "SCALE 1:50 (A3)", L + 3200)
    # section along
    h = cf.h
    Wd = L + 2200 + 3300
    Hd = BLINDING + h + KICKER + 1200 + 1000
    v = dwg.place(Wd, Hd + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 1900.0, 450.0
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + L + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + L, oy + BLINDING), (ox + L, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    yb = oy + BLINDING + c
    v.line((ox + c, yb + db / 2), (ox + L - c, yb + db / 2), "S-DETL-REIN")
    for k in range(n_tr):
        v.circle((ox + c + dtr / 2 + k * st, yb + db + dtr / 2), dtr / 2)
    if b_top is not None:
        v.line((ox + c, top - c - cf.top[0] / 2), (ox + L - c, top - c - cf.top[0] / 2), "S-DETL-REIN")
        v.leader((ox + L * 0.5, top - c - cf.top[0] / 2), (ox + L + 450, top + 600), callout(n_top, b_top, stp, "T1"))
    for p_ in cf.pads:
        a, _b = along(p_)
        cb = p_.col[0] if cf.axis == "x" else p_.col[1]
        v.pline([(ox + a - cb / 2, top), (ox + a - cb / 2, top + KICKER + 900), (ox + a + cb / 2, top + KICKER + 900),
                 (ox + a + cb / 2, top)])
        v.text(p_.ref, ox + a, top + KICKER + 950, 2.0, TextEntityAlignment.BOTTOM_CENTER)
    v.leader((ox + L * 0.3, yb + db / 2), (ox + L + 450, oy - 250), callout(n_long, b_long, sb, "B1"))
    v.dim((ox, oy + BLINDING), (ox + L, oy + BLINDING), -380)
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    _levels(v, ox, oy, top, L, h, basis)
    v.text("COLUMN STARTERS: SEE COLUMN DETAILS (S-301)", ox + L + 450, top + KICKER + 900, 2.0, TextEntityAlignment.MIDDLE_LEFT)
    v.title(f"COMBINED FOOTING {cf.name}: SECTION ALONG", "SCALE 1:50 (A3)", Wd)


# --- strips -----------------------------------------------------------------------------------------------------------------

def _strip_detail(dwg, t, strips, reg, basis) -> None:
    """A strip footing type in section: the strip on its blinding, the wall on it, the bars across and along."""
    s = strips[0]
    c = basis.cover_foundation
    B, h = s.B, s.h
    dtr, st = s.trans
    nl, dl = s.long
    length = sum(x.length for x in strips)
    b_tr = reg.add(f"{t} strips", dtr, "00", {"A": up25(B - 2 * c)}, 1, int(length // st) + len(strips))
    b_l = reg.add(f"{t} strips", dl, "00", {"A": up25(min(length, 11500))}, 1, nl * max(1, math.ceil(length / 11500)))
    Wd = B + 2200 + 3300
    Hd = BLINDING + h + 1500 + 800
    v = dwg.place(Wd, Hd + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 1900.0, 450.0
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + B + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + B, oy + BLINDING), (ox + B, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    xw0, xw1 = ox + B / 2 - 112.5, ox + B / 2 + 112.5
    v.pline([(xw0, top), (xw0, top + 1500), (xw1, top + 1500), (xw1, top)])
    v.text("225 BLOCKWALL", xw1 + 80, top + 1200, 2.0, TextEntityAlignment.MIDDLE_LEFT)
    yb = oy + BLINDING + c
    v.line((ox + c, yb + dtr / 2), (ox + B - c, yb + dtr / 2), "S-DETL-REIN")
    for k in range(nl):
        x = ox + c + dl / 2 + k * (B - 2 * c - dl) / max(nl - 1, 1)
        v.circle((x, yb + dtr + dl / 2), dl / 2)
    v.leader((ox + B * 0.3, yb + dtr / 2), (ox + B + 450, oy - 250), callout(int(1000 // st), b_tr, st, "B1") + " PER m")
    v.leader((ox + c + dl / 2, yb + dtr + dl / 2), (ox + B + 450, top + 300), f"{nl}Y{dl} ALONG ({b_l.mark})")
    v.dim((ox, oy + BLINDING), (ox + B, oy + BLINDING), -380)
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    _levels(v, ox, oy, top, B, h, basis)
    v.title(f"STRIP FOOTING TYPE {t}: SECTION ({len(strips)} NO., {length / 1000:.1f} m)", "SCALE 1:50 (A3)", Wd)


# --- the raft ---------------------------------------------------------------------------------------------------------------

def _raft_detail(dwg, raft, pads, reg, basis) -> None:
    """A typical section through the raft at a column: the slab on its blinding, the bottom mesh (tension under the
    columns) and the top mesh (tension in the spans), the column on it with its starters."""
    c = basis.cover_foundation
    db, sb = raft.bottom
    dt, st = raft.top
    Lx, Ly = raft.x1 - raft.x0, raft.y1 - raft.y0
    for layer, (dia, sp) in (("B1", raft.bottom), ("B2", raft.bottom), ("T1", raft.top), ("T2", raft.top)):
        span, across = (Lx, Ly) if layer in ("B1", "T1") else (Ly, Lx)
        reg.add(f"raft {layer}", dia, "00", {"A": up25(min(span - 2 * c, 11500))}, 1,
                (int((across - 2 * c) // sp) + 1) * max(1, math.ceil((span - 2 * c) / 11500)))
    h = raft.h
    B = 3000.0
    p = max(pads, key=lambda q: q.nu)
    Wd = B + 2200 + 3300
    Hd = BLINDING + h + KICKER + 1200 + 1000
    v = dwg.place(Wd, Hd + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 1900.0, 450.0
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + B + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + B, oy + BLINDING), (ox + B, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    yb = oy + BLINDING + c
    v.line((ox, yb + db / 2), (ox + B, yb + db / 2), "S-DETL-REIN")
    v.line((ox, top - c - dt / 2), (ox + B, top - c - dt / 2), "S-DETL-REIN")
    for k in range(int(B // sb)):
        v.circle((ox + 50 + k * sb, yb + db + db / 2), db / 2)
    for k in range(int(B // st)):
        v.circle((ox + 50 + k * st, top - c - dt - dt / 2), dt / 2)
    _starters(v, p, top, yb, db, basis, ox, B, h, c)
    v.leader((ox + B * 0.25, yb + db / 2), (ox + B + 450, oy - 250), f"Y{db} AT {sb} EACH WAY BOTTOM (B1, B2)")
    v.leader((ox + B * 0.2, top - c - dt / 2), (ox + B + 450, top + 700), f"Y{dt} AT {st} EACH WAY TOP (T1, T2)")
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    _levels(v, ox, oy, top, B, h, basis)
    v.title(f"RAFT {h} THICK: TYPICAL SECTION AT A COLUMN", "SCALE 1:50 (A3)", Wd)


# --- pile caps --------------------------------------------------------------------------------------------------------------

def _cap_detail(dwg, t, caps, reg, basis) -> None:
    cp = caps[0]
    c = basis.cover_foundation
    phi = basis.pile_dia
    L, W = cp.x1 - cp.x0, cp.y1 - cp.y0
    dia, s = cp.bars
    nx = int((W - 2 * c) // s) + 1
    ny = int((L - 2 * c) // s) + 1
    leg = cp.h - 2 * c
    b1 = reg.add(f"{t} ({len(caps)} no.)", dia, "21", {"A": leg, "B": up25(L - 2 * c), "C": leg}, len(caps), nx)
    b2 = reg.add(f"{t} ({len(caps)} no.) ", dia, "21", {"A": leg, "B": up25(W - 2 * c), "C": leg}, len(caps), ny)
    # plan
    v = dwg.place(L + 2600, W + 900 + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 300.0, 450.0
    v.rect(ox, oy, ox + L, oy + W)
    for px, py in cp.piles:
        v.circle((ox + px - cp.x0, oy + py - cp.y0), phi / 2, "S-DETL-CONC-HIDN", fill=False)
    p = cp.pads[0]
    cb, ch = p.col
    mx, my = ox + p.x - cp.x0, oy + p.y - cp.y0
    v.rect(mx - cb / 2, my - ch / 2, mx + cb / 2, my + ch / 2, "S-DETL-SECT")
    for k in range(nx):
        v.line((ox + c, oy + c + dia / 2 + k * s), (ox + L - c, oy + c + dia / 2 + k * s), "S-DETL-REIN")
    for k in range(ny):
        v.line((ox + c + dia / 2 + k * s, oy + c), (ox + c + dia / 2 + k * s, oy + W - c), "S-DETL-REIN")
    v.leader((ox + L - c - 100, oy + c + dia / 2 + s), (ox + L + 250, oy + W * 0.35), callout(nx, b1, s, "B1"))
    v.leader((ox + c + dia / 2 + s, oy + W - c - 100), (ox + L + 250, oy + W * 0.75), callout(ny, b2, s, "B2"))
    v.dim((ox, oy), (ox + L, oy), -260)
    v.dim((ox, oy), (ox, oy + W), -260, vertical=True)
    v.title(f"PILE CAP TYPE {t} ({cp.n} PILE{'S' if cp.n > 1 else ''}): PLAN", "SCALE 1:50 (A3)", L + 2600)
    # section
    h = cp.h
    Wd = L + 2200 + 3300
    Hd = BLINDING + h + 1500 + KICKER + 1200 + 600
    v = dwg.place(Wd, Hd + 16 * 25, 25)
    v.oy += 16 * 25
    ox, oy = 1900.0, 450.0 + 1500
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + L + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + L, oy + BLINDING), (ox + L, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    xs_ = sorted({round(px - cp.x0) for px, _py in cp.piles})
    for xp in xs_:
        v.pline([(ox + xp - phi / 2, oy + BLINDING + 75), (ox + xp - phi / 2, oy - 1500), (ox + xp + phi / 2, oy - 1500),
                 (ox + xp + phi / 2, oy + BLINDING + 75)], "S-DETL-CONC-HIDN")
    yb = oy + BLINDING + 75 + c
    v.pline([(ox + c, top - c), (ox + c, yb), (ox + L - c, yb), (ox + L - c, top - c)], "S-DETL-REIN")
    _starters(v, p, top, yb, dia, basis, ox, L, h, c)
    v.leader((ox + L * 0.3, yb), (ox + L + 450, oy - 250), callout(nx, b1, s, "B1"))
    v.text("PILES: SEE NOTES (75 mm INTO THE CAP)", ox + L + 450, oy - 900, 2.0, TextEntityAlignment.MIDDLE_LEFT)
    v.dim((ox, oy + BLINDING), (ox + L, oy + BLINDING), -380)
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    _levels(v, ox, oy, top, L, h, basis)
    v.title(f"PILE CAP TYPE {t}: SECTION", "SCALE 1:50 (A3)", Wd)


# --- the schedule -----------------------------------------------------------------------------------------------------------

def _type_schedule(dwg, fd) -> None:
    heads = ("TYPE", "NO.", "SIZE (mm)", "DEPTH (mm)", "BARS", "UNDER", "PRESSURE / LOAD")
    widths = (16, 12, 34, 22, 52, 110, 34)
    rows = []
    types: dict = {}
    for p in fd.pads:
        if p.kind == "pad":
            types.setdefault(p.type, []).append(p)
    for t in sorted(types, key=lambda s: int(s[1:])):
        ps = types[t]
        p = ps[0]
        refs = ", ".join(x.ref for x in ps)
        rows.append((t, len(ps), f"{p.B} x {p.B}", p.h, f"Y{p.dia} at {p.spacing} each way",
                     refs[:70] + ("…" if len(refs) > 70 else ""), f"{max(x.p_serv for x in ps):.0f} kN/m²"))
    for cf in fd.combined:
        bars = f"B Y{cf.bottom[0]}@{cf.bottom[1]} / Y{cf.trans[0]}@{cf.trans[1]}" + (f", T Y{cf.top[0]}@{cf.top[1]}" if cf.top else "")
        rows.append((cf.name, 1, f"{cf.Lx:.0f} x {cf.Ly:.0f}", cf.h, bars, ", ".join(p.ref for p in cf.pads),
                     f"{cf.p_serv:.0f} kN/m²"))
    stypes: dict = {}
    for s in fd.strips:
        stypes.setdefault(s.type, []).append(s)
    for t in sorted(stypes, key=lambda q: int(q[2:])):
        s = stypes[t][0]
        rows.append((t, len(stypes[t]), f"{s.B} WIDE", s.h, f"Y{s.trans[0]}@{s.trans[1]}, {s.long[0]}Y{s.long[1]} along",
                     f"walls, {sum(x.length for x in stypes[t]) / 1000:.1f} m", f"{s.p_serv:.0f} kN/m²"))
    if fd.raft:
        r = fd.raft
        rows.append(("RAFT", 1, f"{r.x1 - r.x0:.0f} x {r.y1 - r.y0:.0f}", r.h,
                     f"B Y{r.bottom[0]}@{r.bottom[1]}, T Y{r.top[0]}@{r.top[1]} each way", "the whole building",
                     f"{r.p_serv:.0f} kN/m²"))
    ctypes: dict = {}
    for c in fd.caps:
        ctypes.setdefault(c.type, []).append(c)
    for t in sorted(ctypes, key=lambda q: int(q[2:])):
        c = ctypes[t][0]
        refs = ", ".join(x.pads[0].ref for x in ctypes[t])
        rows.append((t, len(ctypes[t]), f"{c.x1 - c.x0:.0f} x {c.y1 - c.y0:.0f}", c.h,
                     f"{c.n} pile{'s' if c.n > 1 else ''}; Y{c.bars[0]}@{c.bars[1]}", refs[:70] + ("…" if len(refs) > 70 else ""),
                     f"{max(sum(p.gk + p.qk for p in x.pads) for x in ctypes[t]):.0f} kN"))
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
