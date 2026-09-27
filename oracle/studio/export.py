"""Oracle Studio — DXF Export

Purpose:
    Writes the GA as a DXF an engineer or draughtsman can open in AutoCAD: every framing level side by
    side, each with the architecture as a faded underlay, the structural grid with bubbles, columns
    (filled), beams (drawn at their width, with a tag giving number and size), slab panels (outline,
    number, thickness and span type), a title, and a schedule of every element. Standard layer names so
    the drawing can be taken straight into an office template.

Role in Oracle:
    Oracle Studio's output.

Dependencies:
    ezdxf; oracle.studio.project.

Consumers:
    oracle.studio.server, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Units are millimetres ($INSUNITS 4). The architecture underlay is the plan's own linework, not a
    reference to the source file, so the GA drawing stands on its own.
"""

from __future__ import annotations

from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .project import Project

LAYERS = {                          # name: (colour, linetype)
    "S-ARCH-UNDERLAY": (8, "CONTINUOUS"),
    "S-GRID": (1, "DASHDOT"),
    "S-GRID-IDEN": (1, "CONTINUOUS"),
    "S-COLS": (7, "CONTINUOUS"),
    "S-COLS-IDEN": (7, "CONTINUOUS"),
    "S-BEAM": (5, "CONTINUOUS"),
    "S-BEAM-IDEN": (5, "CONTINUOUS"),
    "S-SLAB": (4, "CONTINUOUS"),
    "S-SLAB-IDEN": (4, "CONTINUOUS"),
    "S-ANNO-TTLB": (7, "CONTINUOUS"),
    "S-ANNO-NOTE": (2, "CONTINUOUS"),
    "S-ANNO-DIMS": (3, "CONTINUOUS"),
}
_UNDERLAY_GROUPS = ("wall", "column", "stair", "door", "window")


def export_dxf(project: Project, path, *, with_architecture: bool = True) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    for name, (colour, ltype) in LAYERS.items():
        doc.layers.add(name, color=colour, linetype=ltype if ltype in doc.linetypes else "CONTINUOUS")
    msp = doc.modelspace()
    g = project.grid
    if g is None:
        doc.saveas(path)
        return path
    results = project.analysis()
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    bubble = max(width, height) * 0.018 + 300
    text_h = max(150.0, bubble * 0.35)
    gap = width + bubble * 10
    for k, (lv, res) in enumerate(zip(project.levels, results)):
        ox = k * gap
        if with_architecture:
            drawing = project.plan_drawing(lv.plan.id)
            for group in _UNDERLAY_GROUPS:
                for flat in drawing["groups"].get(group, []):
                    pts = [(flat[i] + ox, flat[i + 1]) for i in range(0, len(flat) - 1, 2)]
                    if len(pts) >= 2:
                        msp.add_lwpolyline(pts, dxfattribs={"layer": "S-ARCH-UNDERLAY"})
        _grid(msp, g, ox, bubble, text_h)
        for s in res["slabs"]:
            for i, j in s["bays"]:
                x0, x1 = g.v[i].pos + ox, g.v[i + 1].pos + ox
                y0, y1 = g.h[j].pos, g.h[j + 1].pos
                msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "S-SLAB"})
            x, y = s["at"]
            _text(msp, f"{s['id']}", x + ox, y + text_h * 0.8, text_h, "S-SLAB-IDEN")
            _text(msp, f"{s['thickness']} THK {s['type'].upper()}", x + ox, y - text_h * 0.8, text_h * 0.7, "S-SLAB-IDEN")
        for b in res["beams"]:
            (ax, ay), (bx, by) = b["a"], b["b"]
            half = b["section"][0] / 2
            if abs(bx - ax) >= abs(by - ay):
                lo, hi = sorted((ax, bx))
                msp.add_lwpolyline([(lo + ox, ay - half), (hi + ox, ay - half), (hi + ox, ay + half), (lo + ox, ay + half)],
                                   close=True, dxfattribs={"layer": "S-BEAM"})
                _text(msp, f"{b['id']} ({b['section'][0]}x{b['section'][1]})", (ax + bx) / 2 + ox, ay + half + text_h * 0.9,
                      text_h * 0.7, "S-BEAM-IDEN")
            else:
                lo, hi = sorted((ay, by))
                msp.add_lwpolyline([(ax - half + ox, lo), (ax + half + ox, lo), (ax + half + ox, hi), (ax - half + ox, hi)],
                                   close=True, dxfattribs={"layer": "S-BEAM"})
                _text(msp, f"{b['id']} ({b['section'][0]}x{b['section'][1]})", ax + half + text_h * 0.9 + ox, (ay + by) / 2,
                      text_h * 0.7, "S-BEAM-IDEN", rotation=90)
        for c in res["columns"]:
            bw, bd = c["section"]
            dx, dy = c.get("offset") or (0, 0)
            x, y = c["x"] + dx + ox, c["y"] + dy
            corners = [(x - bw / 2, y - bd / 2), (x + bw / 2, y - bd / 2), (x + bw / 2, y + bd / 2), (x - bw / 2, y + bd / 2)]
            hatch = msp.add_hatch(color=7, dxfattribs={"layer": "S-COLS"})
            hatch.paths.add_polyline_path(corners, is_closed=True)
            msp.add_lwpolyline(corners, close=True, dxfattribs={"layer": "S-COLS"})
            _text(msp, c["id"], x + bw / 2 + text_h * 0.3, y + bd / 2 + text_h * 0.3, text_h * 0.7, "S-COLS-IDEN",
                  align=TextEntityAlignment.BOTTOM_LEFT)
        title_y = min(ys) - bubble * 4
        _text(msp, f"{res['title'].upper()} GENERAL ARRANGEMENT", min(xs) + ox, title_y, text_h * 2.2, "S-ANNO-TTLB",
              align=TextEntityAlignment.LEFT)
        _text(msp, f"Drawn over the {lv.plan.title.lower()}. Sizes as designed where the BS 8110 design has run, otherwise the initial sizes. "
                   f"Generated by Oracle Studio from {project.sheet.source.name}.", min(xs) + ox, title_y - text_h * 3,
              text_h * 0.8, "S-ANNO-NOTE", align=TextEntityAlignment.LEFT)
        _schedule(msp, res, min(xs) + ox, title_y - text_h * 7, text_h * 0.8)
    doc.saveas(path)
    return path


def _grid(msp, g, ox, bubble, text_h) -> None:
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    top, bottom = max(ys) + bubble * 3, min(ys) - bubble * 3
    left, right = min(xs) - bubble * 3, max(xs) + bubble * 3
    r = bubble / 2
    for a in g.v:
        msp.add_line((a.pos + ox, bottom + r), (a.pos + ox, top - r), dxfattribs={"layer": "S-GRID", "ltscale": bubble / 400})
        for y in (top, bottom):
            msp.add_circle((a.pos + ox, y), r, dxfattribs={"layer": "S-GRID-IDEN"})
            _text(msp, a.label, a.pos + ox, y, text_h * 1.3, "S-GRID-IDEN")
    for a in g.h:
        msp.add_line((left + r + ox, a.pos), (right - r + ox, a.pos), dxfattribs={"layer": "S-GRID", "ltscale": bubble / 400})
        for x in (left, right):
            msp.add_circle((x + ox, a.pos), r, dxfattribs={"layer": "S-GRID-IDEN"})
            _text(msp, a.label, x + ox, a.pos, text_h * 1.3, "S-GRID-IDEN")
    _grid_dims(msp, g, ox, bubble, text_h)


def _grid_dims(msp, g, ox, bubble, text_h) -> None:
    """Grid-to-grid dimension strings above and to the left of the grid: bay by bay, then overall."""
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    style = {"dimtxt": text_h * 0.8, "dimasz": text_h * 0.5, "dimtsz": text_h * 0.45, "dimexo": text_h * 0.4,
             "dimexe": text_h * 0.3, "dimgap": text_h * 0.25, "dimdec": 0, "dimtad": 1}
    attrs = {"layer": "S-ANNO-DIMS"}
    top, left = max(ys), min(xs)
    rows = ((top + bubble * 1.0, sorted(xs)), (top + bubble * 1.8, [min(xs), max(xs)]))
    for base, pts in rows:
        for a, b in zip(pts, pts[1:]):
            msp.add_linear_dim(base=(a + ox, base), p1=(a + ox, top), p2=(b + ox, top), angle=0,
                               override=style, dxfattribs=attrs).render()
    cols = ((left - bubble * 1.0, sorted(ys)), (left - bubble * 1.8, [min(ys), max(ys)]))
    for base, pts in cols:
        for a, b in zip(pts, pts[1:]):
            msp.add_linear_dim(base=(base + ox, a), p1=(left + ox, a), p2=(left + ox, b), angle=90,
                               override=style, dxfattribs=attrs).render()


def _text(msp, text, x, y, h, layer, align=TextEntityAlignment.MIDDLE_CENTER, rotation=0.0) -> None:
    t = msp.add_text(text, height=h, dxfattribs={"layer": layer, "rotation": rotation})
    t.set_placement((x, y), align=align)


def _schedule(msp, res, x, y, h) -> None:
    rows = [("MARK", "TYPE", "POSITION", "SIZE (mm)", "SPAN / LOAD")]
    rows += [(c["id"], "COLUMN", c["ref"], f"{c['section'][0]}x{c['section'][1]}", f"{c['load_kn']} kN") for c in res["columns"]]
    rows += [(b["id"], "BEAM", f"{b['from']}-{b['to']}", f"{b['section'][0]}x{b['section'][1]}", f"{b['span']} mm")
             for b in res["beams"]]
    rows += [(s["id"], "SLAB", s["type"].upper(), f"{s['thickness']} THK", f"{s['lx']} x {s['ly']}") for s in res["slabs"]]
    widths = [h * 6, h * 7, h * 10, h * 8, h * 8]
    per_col = 60
    for n, row in enumerate(rows):
        block, line = divmod(n, per_col)
        bx = x + block * (sum(widths) + h * 4)
        cx = bx
        for cell, w in zip(row, widths):
            _text(msp, str(cell), cx, y - line * h * 1.8, h, "S-ANNO-NOTE", align=TextEntityAlignment.LEFT)
            cx += w
