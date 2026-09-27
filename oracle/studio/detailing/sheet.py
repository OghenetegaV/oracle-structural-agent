"""Oracle Studio — Detail Drawing Sheets

Purpose:
    Neat, plottable detail drawings in DXF: A1 sheets at a stated scale, each with a frame, a title block and
    a notes panel; views laid out left to right, top to bottom, each at its own scale (an elevation at 1:50
    and its sections at 1:25 on the same sheet) with its title and scale underneath; and the drawing marks of
    the Standard Method of Detailing: bar callouts on leaders, section marks, dimension lines that always show
    the true length, concrete hatching, and layers with proper plot line weights.

Role in Oracle:
    Shared by all five detail drawings. The drawings say what to draw; this says how it looks.

Dependencies:
    ezdxf.

Consumers:
    oracle.studio.detailing.*.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from datetime import date
from typing import Optional

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .style import DIMSTYLE as HOUSE_DIMSTYLE, LAYERS as HOUSE_LAYERS, SIZE as HOUSE_SIZE
from .style import TEXT_STYLES as HOUSE_TEXT

A1 = (841.0, 594.0)
MARGIN = 10.0
TITLE_W, TITLE_H = 180.0, 104.0
NOTES_W = 180.0

LAYERS = {                     # name: (colour, lineweight in 1/100 mm, linetype)
    "S-DETL-CONC": (7, 35, "CONTINUOUS"),
    "S-DETL-CONC-HIDN": (8, 18, "DASHED"),
    "S-DETL-HATCH": (8, 9, "CONTINUOUS"),
    "S-DETL-REIN": (1, 50, "CONTINUOUS"),
    "S-DETL-LINK": (3, 30, "CONTINUOUS"),
    "S-DETL-REIN-SECT": (1, 25, "CONTINUOUS"),
    "S-DETL-TEXT": (7, 18, "CONTINUOUS"),
    "S-DETL-LABEL": (2, 18, "CONTINUOUS"),
    "S-DETL-DIMS": (6, 13, "CONTINUOUS"),
    "S-DETL-GRID": (1, 13, "DASHDOT"),
    "S-DETL-SECT": (7, 35, "CONTINUOUS"),
    "S-DETL-TTLB": (7, 50, "CONTINUOUS"),
    "S-DETL-TTLB-THIN": (7, 18, "CONTINUOUS"),
}


class View:
    """A drawing view: local real-size millimetres mapped onto the sheet at the view's own scale."""

    def __init__(self, dwg: "Drawing", ox: float, oy: float, scale: int):
        self.d, self.ox, self.oy, self.scale = dwg, ox, oy, scale
        self.f = dwg.scale / scale

    def p(self, x: float, y: float) -> tuple:
        return (self.ox + x * self.f, self.oy + y * self.f)

    def line(self, a, b, layer="S-DETL-CONC"):
        self.d.msp.add_line(self.p(*a), self.p(*b), dxfattribs={"layer": layer})

    def pline(self, pts, layer="S-DETL-CONC", closed=False):
        self.d.msp.add_lwpolyline([self.p(*q) for q in pts], close=closed, dxfattribs={"layer": layer})

    def rect(self, x0, y0, x1, y1, layer="S-DETL-CONC"):
        self.pline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], layer, closed=True)

    def circle(self, c, r, layer="S-DETL-REIN-SECT", fill=True):
        centre = self.p(*c)
        rr = r * self.f
        if fill:
            h = self.d.msp.add_hatch(color=1, dxfattribs={"layer": layer})
            h.paths.add_edge_path().add_arc(centre, rr, 0, 360)
        self.d.msp.add_circle(centre, rr, dxfattribs={"layer": layer})

    def hatch_concrete(self, pts):
        h = self.d.msp.add_hatch(color=8, dxfattribs={"layer": "S-DETL-HATCH"})
        h.set_pattern_fill("AR-CONC", scale=self.d.scale * 0.02)
        h.paths.add_polyline_path([self.p(*q) for q in pts], is_closed=True)

    def text(self, s, x, y, h=2.5, align=TextEntityAlignment.MIDDLE_CENTER, layer="S-DETL-TEXT", rot=0.0,
             style="ORACLE", width=1.0, colour=None):
        self.d.text(s, self.p(x, y), h, align, layer, rot, style=style, width=width, colour=colour)

    def dim(self, a, b, offset, vertical=False, text=None, house=False, layer="S-DETL-DIMS"):
        """Aligned dimension between two local points, the dimension line `offset` (local mm) away."""
        pa, pb = self.p(*a), self.p(*b)
        if vertical:
            base = (pa[0] + offset * self.f, pa[1])
            angle = 90
        else:
            base = (pa[0], pa[1] + offset * self.f)
            angle = 0
        ov = dict(self.d.beam_dim if house == "beam" else self.d.house_dim if house else self.d.dimstyle)
        ov["dimlfac"] = 1.0 / self.f
        dim = self.d.msp.add_linear_dim(base=base, p1=pa, p2=pb, angle=angle,
                                        dimstyle=HOUSE_DIMSTYLE if house else "EZDXF", override=ov,
                                        text=text or "<>", dxfattribs={"layer": layer})
        dim.render()

    def leader(self, at, to, label, layer="S-DETL-LABEL", h=2.5):
        """A leader from a bar (local point `at`) to a label placed at local point `to`."""
        a, b = self.p(*at), self.p(*to)
        self.d.msp.add_line(a, b, dxfattribs={"layer": layer})
        self.d.msp.add_circle(a, 0.6 * self.d.scale, dxfattribs={"layer": layer})
        right = b[0] >= a[0]
        shelf = (b[0] + (1 if right else -1) * 3 * self.d.scale, b[1])
        self.d.msp.add_line(b, shelf, dxfattribs={"layer": layer})
        self.d.text(label, (shelf[0] + (1 if right else -1) * 1 * self.d.scale, shelf[1]), h,
                    TextEntityAlignment.MIDDLE_LEFT if right else TextEntityAlignment.MIDDLE_RIGHT, layer)

    def section_mark(self, x, y0, y1, label):
        """A section cut across a member: a line with arrows pointing the way of view and the letter at each end."""
        s = self.d.scale
        for y, sign in ((y0, -1), (y1, 1)):
            p = self.p(x, y)
            q = (p[0], p[1] + sign * 6 * s)
            self.d.msp.add_line(p, q, dxfattribs={"layer": "S-DETL-SECT"})
            self.d.msp.add_lwpolyline([(q[0], q[1]), (q[0] + 3 * s, q[1])], dxfattribs={"layer": "S-DETL-SECT", "const_width": 0.8 * s})
            self.d.text(label, (q[0] - 2.5 * s, q[1] + sign * 1.5 * s), 3.5, TextEntityAlignment.MIDDLE_CENTER, "S-DETL-SECT")

    def title(self, text, sub, w_local):
        """The view's title and scale, underlined, centred under the view."""
        s = self.d.scale
        cx = self.ox + w_local * self.f / 2
        y = self.oy - 9 * s
        self.d.text(text, (cx, y), 4.0, TextEntityAlignment.BOTTOM_CENTER, "S-DETL-TEXT")
        width = len(text) * 3.0 * s
        self.d.msp.add_line((cx - width / 2, y - 1 * s), (cx + width / 2, y - 1 * s), dxfattribs={"layer": "S-DETL-TTLB"})
        self.d.text(sub, (cx, y - 5 * s), 2.5, TextEntityAlignment.MIDDLE_CENTER, "S-DETL-TEXT")


class Drawing:
    """A set of A1 sheets in one DXF. Views are placed in reading order; a new sheet starts when one is full."""

    def __init__(self, title: str, project: str, number: str, scale: int = 50, notes: Optional[list] = None,
                 scale_text: Optional[str] = None, info: Optional[dict] = None):
        self.title, self.project, self.number, self.scale = title, project, number, scale
        self.info = dict(info or {})             # the title block: project title, location, drawn/checked/approved
        self.scale_text = scale_text or f"1:{scale} (SECTIONS 1:25 UNLESS NOTED) AT A1"
        self.notes = notes or []
        self.doc = ezdxf.new("R2018", setup=True)
        self.doc.header["$INSUNITS"] = 4
        self.doc.header["$LWDISPLAY"] = 1
        self.msp = self.doc.modelspace()
        for name, (colour, lw, lt) in LAYERS.items():
            layer = self.doc.layers.add(name, color=colour, linetype=lt if lt in self.doc.linetypes else "CONTINUOUS")
            layer.dxf.lineweight = lw
        if "ORACLE" not in self.doc.styles:
            self.doc.styles.add("ORACLE", font="arial.ttf")
        # the office's house style (oracle.studio.detailing.style); linetypes sized in printed mm at this scale
        for name, desc, dashes in (("HIDDEN2", "Hidden2 __ __ __", (3.0, -1.5)),
                                   ("CENTER2", "Center2 ____ _ ____ _", (8.0, -1.5, 1.5, -1.5))):
            if name in self.doc.linetypes:
                self.doc.linetypes.remove(name)
            pattern = [sum(abs(x) for x in dashes) * scale] + [x * scale for x in dashes]
            self.doc.linetypes.add(name, pattern=pattern, description=desc)
        for name, (colour, lw, lt) in HOUSE_LAYERS.items():
            if name not in self.doc.layers:
                layer = self.doc.layers.add(name, color=colour, linetype=lt if lt in self.doc.linetypes else "CONTINUOUS")
                layer.dxf.lineweight = lw
        for name, (font, width) in HOUSE_TEXT.items():
            if name not in self.doc.styles:
                self.doc.styles.add(name, font=font).dxf.width = width
        s = scale
        self.house_dim = {"dimtxt": HOUSE_SIZE["dim_text"] * s, "dimasz": 1.2 * s, "dimexo": 1.0 * s, "dimexe": 1.5 * s,
                          "dimgap": 0.7 * s, "dimdle": 0.0, "dimblk": "OBLIQUE", "dimdec": 0, "dimtad": 1, "dimtih": 0,
                          "dimtoh": 0, "dimtix": 1, "dimtxsty": "Century Gothic_2", "dimclrd": 256, "dimclre": 256, "dimclrt": 7}
        self.beam_dim = {"dimtxt": 2.0 * s, "dimasz": 1.0 * s, "dimexo": 1.0 * s, "dimexe": 1.0 * s, "dimgap": 0.6 * s,
                         "dimdle": 0.0, "dimblk": "OBLIQUE", "dimdec": 0, "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtix": 1,
                         "dimtxsty": "Rebar Label ARIALN", "dimclrd": 5, "dimclre": 5, "dimclrt": 5}
        if HOUSE_DIMSTYLE not in self.doc.dimstyles:
            self.doc.dimstyles.new(HOUSE_DIMSTYLE, dxfattribs={k: v for k, v in self.house_dim.items() if k != "dimblk"})
        self.dimstyle = {"dimtxt": 2.2 * s, "dimasz": 1.8 * s, "dimexo": 1.0 * s, "dimexe": 1.2 * s, "dimgap": 0.8 * s,
                         "dimtsz": 1.2 * s, "dimdec": 0, "dimtad": 1, "dimtxsty": "ORACLE", "dimclrd": 6, "dimclre": 6}
        self.sheets: list = []
        self._new_sheet()

    # --- text ---------------------------------------------------------------------------------------------------

    def text(self, s, at, h_paper, align=TextEntityAlignment.MIDDLE_LEFT, layer="S-DETL-TEXT", rot=0.0,
             style="ORACLE", width=1.0, colour=None):
        attribs = {"layer": layer, "style": style, "rotation": rot, "width": width}
        if colour is not None:
            attribs["color"] = colour
        t = self.msp.add_text(str(s), height=h_paper * self.scale, dxfattribs=attribs)
        t.set_placement(at, align=align)

    # --- sheets and layout -----------------------------------------------------------------------------------------

    def _new_sheet(self) -> None:
        s = self.scale
        n = len(self.sheets)
        ox = n * (A1[0] + 40) * s
        self.sheets.append({"ox": ox, "oy": 0.0})
        W, H = A1[0] * s, A1[1] * s
        m = MARGIN * s
        self.msp.add_lwpolyline([(ox, 0), (ox + W, 0), (ox + W, H), (ox, H)], close=True, dxfattribs={"layer": "S-DETL-TTLB-THIN"})
        self.msp.add_lwpolyline([(ox + m, m), (ox + W - m, m), (ox + W - m, H - m), (ox + m, H - m)], close=True,
                                dxfattribs={"layer": "S-DETL-TTLB"})
        # the area views may use: all but the right-hand column (notes above the title block)
        self._area = (ox + m + 8 * s, m + 8 * s, ox + W - m - NOTES_W * s - 8 * s, H - m - 8 * s)
        self._cursor = [self._area[0], self._area[3]]
        self._row_h = 0.0

    def place(self, w_local: float, h_local: float, scale: int, gap: float = 22.0) -> View:
        """Room for a view of the given real size at the given scale; returns the View with its origin at the
        view's bottom-left. Views flow left to right, then down; a new sheet when this one is full."""
        f = self.scale / scale
        w, h = w_local * f, h_local * f
        g = gap * self.scale
        x0, y0, x1, y1 = self._area
        if self._cursor[0] + w > x1 and self._cursor[0] > x0:
            self._cursor = [x0, self._cursor[1] - self._row_h - g]
            self._row_h = 0.0
        if self._cursor[1] - h - g * 0.5 < y0 and self._cursor[1] < y1:
            self._new_sheet()
            x0, y0, x1, y1 = self._area
        ox, top = self._cursor
        oy = top - h
        self._cursor[0] = ox + w + g
        self._row_h = max(self._row_h, h + 12 * self.scale)
        return View(self, ox, oy, scale)

    def fit_scale(self, w_local: float, h_local: float, scales=(50, 100, 125, 150, 200, 250, 500)) -> int:
        """The largest standard scale at which a view of this real size fits on an empty sheet."""
        x0, y0, x1, y1 = self._area
        for sc in scales:
            f = self.scale / sc
            if w_local * f <= (x1 - x0) and h_local * f <= (y1 - y0) - 30 * self.scale:
                return sc
        return scales[-1]

    def break_row(self) -> None:
        x0, _, _, _ = self._area
        self._cursor = [x0, self._cursor[1] - self._row_h - 22 * self.scale]
        self._row_h = 0.0

    # --- finishing -------------------------------------------------------------------------------------------------

    def finish(self, path) -> None:
        total = len(self.sheets)
        for k, sh in enumerate(self.sheets, start=1):
            self._title_block(sh["ox"], k, total)
            self._notes(sh["ox"])
        self.doc.saveas(path)

    def _title_block(self, ox: float, k: int, total: int) -> None:
        """The title block, bottom right. Logos and the project code are left as empty boxes for the engineer."""
        s = self.scale
        W = A1[0] * s
        m = MARGIN * s
        x1, y0 = ox + W - m, m
        x0, y1 = x1 - TITLE_W * s, y0 + TITLE_H * s
        info = self.info
        thin = {"layer": "S-DETL-TTLB-THIN"}
        self.msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "S-DETL-TTLB"})
        # rows from the bottom: drawing number | scale + project code | drawn / checked / approved | drawing |
        # project + location | logos
        heights = [14, 12, 16, 14, 24, 24]
        ys = [y0]
        for h in heights:
            ys.append(ys[-1] + h * s)
        for y in ys[1:-1]:
            self.msp.add_line((x0, y), (x1, y), dxfattribs=thin)
        c = lambda t, x, y, h, al=TextEntityAlignment.MIDDLE_LEFT: self.text(t, (x, y), h, al, "S-DETL-TEXT")  # noqa: E731
        lab = lambda t, x, y: c(t, x + 2 * s, y - 2.6 * s, 1.6)                                               # noqa: E731
        half = x0 + TITLE_W / 2 * s
        third = TITLE_W / 3 * s
        # logos (empty)
        self.msp.add_line((half, ys[5]), (half, ys[6]), dxfattribs=thin)
        lab("COMPANY LOGO", x0, ys[6])
        lab("CLIENT LOGO", half, ys[6])
        # project and location
        lab("PROJECT", x0, ys[5])
        title = (info.get("title") or self.project).upper()
        lines = _wrap(title, 44)[:2]
        for n, line in enumerate(lines):
            c(line, x0 + 3 * s, ys[5] - (8 + 5 * n) * s, 3.2)
        lab("LOCATION", x0, ys[4] + 7 * s)
        c((info.get("location") or "").upper()[:60], x0 + 18 * s, ys[4] + 4.4 * s, 2.4)
        # drawing
        lab("DRAWING TITLE", x0, ys[4])
        c(self.title.upper()[:48], x0 + 3 * s, ys[3] + 5 * s, 4.0)
        # drawn / checked / approved
        for n, (role, who, when) in enumerate((("DRAWN BY", "drawn_by", "drawn_date"), ("CHECKED BY", "checked_by", "checked_date"),
                                               ("APPROVED BY", "approved_by", "approved_date"))):
            xa = x0 + n * third
            if n:
                self.msp.add_line((xa, ys[2]), (xa, ys[3]), dxfattribs=thin)
            lab(role, xa, ys[3])
            c((info.get(who) or "").upper()[:22], xa + 2 * s, ys[3] - 8 * s, 2.4)
            c(("DATE  " + (info.get(when) or "")).upper()[:24], xa + 2 * s, ys[2] + 2.6 * s, 1.8)
        # scale | project code (empty)
        self.msp.add_line((half, ys[1]), (half, ys[2]), dxfattribs=thin)
        lab("SCALE", x0, ys[2])
        c(self.scale_text, x0 + 3 * s, ys[1] + 4 * s, 2.0)
        lab("PROJECT CODE", half, ys[2])
        # drawing number and sheet
        self.msp.add_line((half, y0), (half, ys[1]), dxfattribs=thin)
        lab("DRAWING NO.", x0, ys[1])
        c(self.number, x0 + 3 * s, y0 + 5 * s, 3.5)
        lab("SHEET", half, ys[1])
        c(f"{k} OF {total}", half + 3 * s, y0 + 5 * s, 3.5)

    def _notes(self, ox: float) -> None:
        s = self.scale
        W, H = A1[0] * s, A1[1] * s
        m = MARGIN * s
        x0 = ox + W - m - NOTES_W * s
        y_top = H - m
        y_bot = m + TITLE_H * s
        self.msp.add_line((x0, y_bot), (x0, y_top), dxfattribs={"layer": "S-DETL-TTLB"})
        self.text("NOTES", (x0 + 4 * s, y_top - 7 * s), 3.5, TextEntityAlignment.MIDDLE_LEFT, "S-DETL-TEXT")
        y = y_top - 14 * s
        for n, note in enumerate(self.notes, start=1):
            for k, line in enumerate(_wrap(note, 62)):
                self.text(f"{n}." if k == 0 else "", (x0 + 4 * s, y), 2.2, TextEntityAlignment.MIDDLE_LEFT)
                self.text(line, (x0 + 10 * s, y), 2.2, TextEntityAlignment.MIDDLE_LEFT)
                y -= 4.2 * s
            y -= 1.8 * s
            if y < y_bot + 8 * s:
                break


def _wrap(text: str, width: int) -> list:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


def general_notes(basis, extra: Optional[list] = None) -> list:
    """The notes every detail sheet carries."""
    return [
        "All dimensions are in millimetres and levels in metres, unless noted. Do not scale from this drawing.",
        f"Concrete grade C{int(basis.fcu)} (fcu = {basis.fcu:g} N/mm²), maximum aggregate 20 mm.",
        f"Reinforcement: Y = high-yield deformed bars, fy = {basis.fy:g} N/mm² (BS 4449); R = mild steel, fyv = {basis.fyv:g} N/mm².",
        f"Nominal cover to the outermost bars (links): slabs {basis.cover_slab:g}, beams {basis.cover_beam:g}, columns "
        f"{basis.cover_column:g}, foundations {basis.cover_foundation:g} mm.",
        "Bar labels follow the Standard Method of Detailing: number, type and size, bar mark, spacing, layer "
        "(e.g. 12Y16-03-150 B1). T1/T2 and B1/B2 are the outer and inner top and bottom layers.",
        "Bar shapes and cutting lengths to BS 8666:2005; see the bar bending schedule.",
        "Laps and anchorages to BS 8110-1 Table 3.27 unless dimensioned; laps to be staggered where possible.",
    ] + (extra or [])
