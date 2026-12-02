"""Oracle Studio — Detail Drawing Sheets

Purpose:
    Neat, plottable detail drawings in DXF, set out as the office sets out its own: everything drawn full size in
    model space, and every sheet a paper-space layout on the office's A3 sheet template (its frame, notes,
    legend, revisions and title block, copied from the office's own drawing: templates/a3_sheet.dxf) with a
    viewport onto that sheet's part of the model at the sheet's scale. Views are laid out left to right, top to
    bottom; and the drawing marks of the Standard Method of Detailing: bar callouts on leaders, section marks,
    dimension lines that always show the true length, concrete hatching, and layers with proper plot line
    weights.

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
from pathlib import Path
from typing import Optional

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .style import DIMSTYLE as HOUSE_DIMSTYLE, LAYERS as HOUSE_LAYERS, SIZE as HOUSE_SIZE
from .style import TEXT_STYLES as HOUSE_TEXT
from .rules import detailing_code

A1 = (841.0, 594.0)
A3 = (420.0, 297.0)
MARGIN = 10.0
TITLE_W, TITLE_H = 180.0, 104.0
NOTES_W = 180.0
# The office's A3 sheet (templates/a3_sheet.dxf, paper mm): the viewport onto the model sits left of the notes and
# title block strip. Sheets are laid out in "A1 mm" (the scale s the drawings are sized for, as 1:s on A1); the A3
# sheet shows the same at 1:2s, as the office's own sheets do (their 1:100 on A3).
VP_BOX = (1.14, 9.10, 336.47, 293.62)
PAPER = 2
TEMPLATE = Path(__file__).resolve().parent / "templates" / "a3_sheet.dxf"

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
    """A drawing view. Everything is drawn at its true size in millimetres (1:1 in the DXF); only text, symbols
    and the sheet round the view are sized for the sheet's plot scale."""

    def __init__(self, dwg: "Drawing", ox: float, oy: float, scale: int):
        self.d, self.ox, self.oy, self.scale = dwg, ox, oy, scale
        self.f = 1.0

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
        ov = dict(self.d.beam_dim if house == "beam" else self.d.small_dim if house == "small" else
                  self.d.col_dim(1.0) if house == "col" else self.d.col_dim(0.5) if house == "col_small" else
                  self.d.stair_dim if house == "stair" else
                  self.d.house_dim if house else self.d.dimstyle)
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
        self.sheet_titles: dict = {}                 # sheet number -> its own title (else the drawing's)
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
        self.sheets: list = []
        self._next_ox = 0.0
        self._new_sheet()
        if HOUSE_DIMSTYLE not in self.doc.dimstyles:
            self.doc.dimstyles.new(HOUSE_DIMSTYLE, dxfattribs={k: v for k, v in self.house_dim.items() if k != "dimblk"})

    @property
    def house_dim(self) -> dict:
        s = self.scale
        return {"dimtxt": HOUSE_SIZE["dim_text"] * s, "dimasz": 1.2 * s, "dimexo": 1.0 * s, "dimexe": 1.5 * s,
                          "dimgap": 0.7 * s, "dimdle": 0.0, "dimblk": "OBLIQUE", "dimdec": 0, "dimtad": 1, "dimtih": 0,
                          "dimtoh": 0, "dimtix": 1, "dimtxsty": "Century Gothic_2", "dimclrd": 256, "dimclre": 256, "dimclrt": 7}

    @property
    def beam_dim(self) -> dict:
        s = self.scale
        return {"dimtxt": 2.0 * s, "dimasz": 1.0 * s, "dimexo": 1.0 * s, "dimexe": 1.0 * s, "dimgap": 0.6 * s,
                         "dimdle": 0.0, "dimblk": "OBLIQUE", "dimdec": 0, "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtix": 1,
                         "dimtxsty": "Rebar Label ARIALN", "dimclrd": 5, "dimclre": 5, "dimclrt": 5}

    def col_dim(self, f: float = 1.0) -> dict:
        """The office's column dimensions (its D50 style, and D25 at f = 0.5): architectural ticks, romans text."""
        s = self.scale * f
        return {"dimtxt": 1.75 * s, "dimasz": 1.0 * s, "dimexo": 1.0 * s, "dimexe": 1.5 * s, "dimgap": 0.6 * s * f,
                "dimdle": 1.5 * s, "dimblk": "ARCHTICK", "dimdec": 0, "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtix": 1,
                "dimtxsty": "DIMENSION", "dimclrd": 250, "dimclre": 250, "dimclrt": 7}

    @property
    def stair_dim(self) -> dict:
        """The office's stair dimensions (its "50a" style): architectural ticks, Arial text."""
        s = self.scale
        return {"dimtxt": 2.5 * s, "dimasz": 1.2 * s, "dimexo": 1.0 * s, "dimexe": 1.0 * s, "dimgap": 0.4 * s,
                "dimdle": 1.0 * s, "dimblk": "ARCHTICK", "dimdec": 0, "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtix": 1,
                "dimtxsty": "Standard", "dimclrd": 256, "dimclre": 256, "dimclrt": 7}

    @property
    def small_dim(self) -> dict:
        """Dimensions on small full-size details on a large-scale sheet (column sections)."""
        s = self.scale
        return {"dimtxt": 0.9 * s, "dimasz": 0.5 * s, "dimexo": 0.4 * s, "dimexe": 0.5 * s, "dimgap": 0.3 * s,
                "dimdle": 0.0, "dimblk": "OBLIQUE", "dimdec": 0, "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtix": 1,
                "dimtxsty": "romans", "dimclrd": 3, "dimclre": 3, "dimclrt": 3}

    @property
    def dimstyle(self) -> dict:
        s = self.scale
        return {"dimtxt": 2.2 * s, "dimasz": 1.8 * s, "dimexo": 1.0 * s, "dimexe": 1.2 * s, "dimgap": 0.8 * s,
                         "dimtsz": 1.2 * s, "dimdec": 0, "dimtad": 1, "dimtxsty": "ORACLE", "dimclrd": 6, "dimclre": 6}

    # --- text ---------------------------------------------------------------------------------------------------

    def text(self, s, at, h_paper, align=TextEntityAlignment.MIDDLE_LEFT, layer="S-DETL-TEXT", rot=0.0,
             style="ORACLE", width=1.0, colour=None):
        attribs = {"layer": layer, "style": style, "rotation": rot, "width": width}
        if colour is not None:
            attribs["color"] = colour
        t = self.msp.add_text(str(s), height=h_paper * self.scale, dxfattribs=attribs)
        t.set_placement(at, align=align)
        return t

    # --- sheets and layout -----------------------------------------------------------------------------------------

    def _sheet_size(self) -> tuple:
        """The part of the model one sheet shows, mm: its viewport at this scale."""
        return ((VP_BOX[2] - VP_BOX[0]) * PAPER * self.scale, (VP_BOX[3] - VP_BOX[1]) * PAPER * self.scale)

    def _new_sheet(self, scale: Optional[int] = None) -> None:
        """A new sheet at `scale` (the plot scale its text is sized for), to the right of the last."""
        if scale:
            self.scale = scale
        s = self.scale
        ox = self._next_ox
        W, _H = self._sheet_size()
        self._next_ox = ox + W + 40 * s
        self.sheets.append({"ox": ox, "oy": 0.0, "scale": s, "views": 0})
        self._layout()

    def _layout(self) -> None:
        s, ox = self.scale, self.sheets[-1]["ox"]
        W, H = self._sheet_size()
        m = 4 * s
        self._area = (ox + m, m, ox + W - m, H - m)
        self._cursor = [self._area[0], self._area[3]]
        self._row_h = 0.0
        self._shelves = []                  # the rows on this sheet: [top, height, x reached, open]

    def use_scale(self, scale: int) -> None:
        """Views after this are for a sheet at `scale`: the current sheet takes it if nothing is on it yet,
        otherwise a new sheet starts."""
        if scale == self.scale:
            return
        sh = self.sheets[-1]
        if sh["views"] == 0:
            self.scale = sh["scale"] = scale
            self._next_ox = sh["ox"] + self._sheet_size()[0] + 40 * scale
            self._layout()
        else:
            self._new_sheet(scale)

    GAP = 7.0                               # between views, printed mm (A1): room for a title under a view, no more
    ROW_EXTRA = 2.0                         # under a row (views hold their own titles)

    def place(self, w_local: float, h_local: float, scale: int, gap: float = 22.0) -> View:
        """Room for a view of the given real size (mm), to be plotted at `scale`: the view is drawn at true size on
        a sheet of that scale (a new sheet if the scale changes). Views go left to right in rows; a view goes into
        the first row on the sheet with room for it, the last row grows to take it, or a new row starts under it;
        only when the sheet has no room does a new sheet start. Views keep just enough space between them to read."""
        self.use_scale(scale)
        s = self.scale
        w, h = w_local, h_local
        g = min(gap, self.GAP) * s
        extra = self.ROW_EXTRA * s
        x0, y0, x1, y1 = self._area

        def put(shelf):
            ox, top = shelf[2], shelf[0]
            shelf[2] = ox + w + g
            shelf[1] = max(shelf[1], h + extra)
            self.sheets[-1]["views"] += 1
            self._cursor = [shelf[2], top]
            self._row_h = shelf[1]
            return View(self, ox, top - h, scale)
        shelves = self._shelves
        for n, shelf in enumerate(shelves):
            if not shelf[3] or shelf[2] + w > x1 + 1:
                continue
            last = n == len(shelves) - 1
            if h + extra <= shelf[1] + 1 or (last and shelf[0] - h >= y0):
                return put(shelf)
        top = (shelves[-1][0] - shelves[-1][1] - g) if shelves else y1
        if top - h < y0 and shelves:
            self._new_sheet()
            return self.place(w_local, h_local, scale, gap)
        shelf = [top, 0.0, x0, True]
        shelves.append(shelf)
        return put(shelf)

    def _room(self, w: float, h: float) -> bool:
        """Whether a view of this size fits on the current sheet without starting a new one."""
        x0, y0, x1, _y1 = self._area
        g, extra = self.GAP * self.scale, self.ROW_EXTRA * self.scale
        for n, shelf in enumerate(self._shelves):
            if shelf[3] and shelf[2] + w <= x1 + 1 and (h + extra <= shelf[1] + 1 or
                                                     (n == len(self._shelves) - 1 and shelf[0] - h >= y0)):
                return True
        top = (self._shelves[-1][0] - self._shelves[-1][1] - g) if self._shelves else self._area[3]
        return top - h >= y0

    def fit_scale(self, w_local: float, h_local: float, scales=(50, 100, 125, 150, 200, 250, 500)) -> int:
        """The largest standard scale at which a view of this real size fits on an empty sheet."""
        uw = (VP_BOX[2] - VP_BOX[0]) * PAPER - 16
        uh = (VP_BOX[3] - VP_BOX[1]) * PAPER - 16 - 30
        for sc in scales:
            if w_local / sc <= uw and h_local / sc <= uh:
                return sc
        return scales[-1]

    def break_row(self) -> None:
        """What follows starts a new row: the rows so far take no more views (a new group, e.g. the next floor)."""
        for shelf in self._shelves:
            shelf[3] = False

    # --- finishing -------------------------------------------------------------------------------------------------

    def finish(self, path) -> None:
        """The drawing's own notes as a last view, then every sheet as a paper-space layout on the office's A3
        template with a viewport onto its part of the model, and save."""
        if self.notes:
            self._notes_view()
        sheets = [sh for sh in self.sheets if sh["views"] or sh is self.sheets[0]]
        total = len(sheets)
        if TB_APP not in self.doc.appids:
            self.doc.appids.new(TB_APP)
        from ezdxf.addons import Importer
        tdoc = _template()
        imp = Importer(tdoc, self.doc)
        layouts = []
        for k, sh in enumerate(sheets, start=1):
            self.scale = s = sh["scale"]
            ox = sh["ox"]
            W, H = self._sheet_size()
            # the sheet's edge in the model, on a layer that does not plot, so the model shows where each sheet is
            self.msp.add_lwpolyline([(ox, 0), (ox + W, 0), (ox + W, H), (ox, H)], close=True, dxfattribs={"layer": "Defpoints"})
            name = self.number if total == 1 else f"{self.number} ({k})"
            lay = self.doc.layouts.new(name)
            lay.page_setup(size=A3, margins=(0, 0, 0, 0), units="mm", offset=(0, 0), rotation=0, scale=1,
                           name="ISO_full_bleed_A3_(420.00_x_297.00_MM)", device="DWG To PDF.pc3")
            imp.import_entities(list(tdoc.modelspace()), lay)
            vx0, vy0, vx1, vy1 = VP_BOX
            vp = lay.add_viewport(center=((vx0 + vx1) / 2, (vy0 + vy1) / 2), size=(vx1 - vx0, vy1 - vy0),
                                  view_center_point=(ox + W / 2, H / 2), view_height=(vy1 - vy0) * PAPER * s)
            vp.dxf.layer = "Defpoints"
            layouts.append((lay, k, s))
        imp.finalize()
        if "Layout1" in self.doc.layouts and not len(self.doc.layouts.get("Layout1")):
            self.doc.layouts.delete("Layout1")          # ezdxf's empty default; the sheets are the layouts now
        for lay, k, s in layouts:
            self._fill_sheet(lay, k, total, s, Path(path).name)
        self.sheets = sheets
        self.doc.saveas(path)

    def _fill_sheet(self, lay, k: int, total: int, s: int, file_name: str) -> None:
        """The title block's fields on one sheet: the drawing's own (title, scale, sheet, drawing code, file) and the
        engineer's (Details step), each tagged so the engineer's can be rewritten in the finished DXF."""
        for e in lay.query("MTEXT"):
            if detailing_code() in ("ec2", "aci318") and e.text.startswith("15. MINIMUM LAP LENGTHS") and "\\P16." in e.text:
                e.text = lap_note() + e.text[e.text.index("\\P16."):]      # item 16 stays as the office wrote it
            key = {"DRAWING LIST": "drawing_title", "1:100": "scale", "1 of 1": "sheet"}.get(e.plain_text().strip())
            if key:
                e.set_xdata(TB_APP, [(1000, key)])
            if key == "drawing_title":
                e.text = "\\pxqc;" + self.sheet_titles.get(k, self.title).upper()
            elif key == "scale":
                e.text = f"1:{PAPER * s}"
            elif key == "sheet":
                e.text = f"{k} of {total}"

        def put(key, x, y, h, value=None, align=TextEntityAlignment.BOTTOM_LEFT, width=0.85):
            text = value if value is not None else title_block_text(key, self.info, self.project)
            t = lay.add_text(text, height=h, dxfattribs={"layer": "TITLE1", "style": "Romans", "width": width})
            t.set_placement(_paper(x, y), align=align)
            t.set_xdata(TB_APP, [(1000, key)])
        for key, x, y in (("drawn_by", 2651.4, 2596.06), ("checked_by", 2652.8, 2588.60), ("approved_by", 2653.6, 2581.41)):
            put(key, x, y, 1.15)
        for key, y in (("drawn_date", 2592.18), ("checked_date", 2585.21), ("approved_date", 2577.52)):
            put(key, 2649.6, y, 1.15)
        put("title:0", 2645.3, 2571.3, 1.4)
        put("title:1", 2645.3, 2568.9, 1.4)
        put("location", 2710.6, 2571.9, 0.95)
        put("project_code", 2674.7, 2562.1, 1.19, align=TextEntityAlignment.BOTTOM_CENTER)
        put("drawing_code", 2700.5, 2562.1, 1.19, value=self.number, align=TextEntityAlignment.BOTTOM_CENTER)
        put("cad_ref", 2315.0, 2562.31, 1.0, value=file_name[:52])
        put("original_size", 2375.6, 2562.31, 1.1, value="A3")

    def _notes_view(self) -> None:
        """The drawing's own notes (the office's general notes are on its sheet template and General Note sheet)."""
        s = self.scale
        h = 2.0
        W = 150 * s

        def lines_of(notes):
            out = []
            for n, note in enumerate(notes, start=1):
                for k, line in enumerate(_wrap(note, 70)):
                    out.append((f"{n}." if k == 0 else "", line))
            return out

        # only where they fit on the last sheet: they never take a sheet of their own. Where the drawing's notes do
        # not fit, the design code note (a Eurocode project's) is placed alone: it says what governs.
        lines = lines_of(self.notes)
        H = (len(lines) + 3) * h * 1.7 * s
        if not self._room(W, H):
            code = [n for n in self.notes if n.startswith("DESIGN CODE:")]
            lines = lines_of(code)
            H = (len(lines) + 3) * h * 1.7 * s
            if not code or not self._room(W, H):
                return
        v = self.place(W, H, self.scale)
        v.text("NOTES:", 0, H - 2 * h * s, 3.0, TextEntityAlignment.BOTTOM_LEFT, "S-DETL-TEXT", style="Romans")
        y = H - 4.4 * h * s
        for num, line in lines:
            if num:
                v.text(num, 0, y, h, TextEntityAlignment.BOTTOM_LEFT, "S-DETL-TEXT", style="Romans")
            v.text(line, 6 * s, y, h, TextEntityAlignment.BOTTOM_LEFT, "S-DETL-TEXT", style="Romans")
            y -= h * 1.7 * s


_TEMPLATE_DOC = None


def _template():
    """The office's A3 sheet, read once."""
    global _TEMPLATE_DOC
    if _TEMPLATE_DOC is None:
        _TEMPLATE_DOC = ezdxf.readfile(TEMPLATE)
    return _TEMPLATE_DOC


def _paper(x: float, y: float) -> tuple:
    """A point of the office's template drawing (where it was drawn) on the A3 sheet."""
    return (x - 2306.19, y - 2561.35 + (A3[1] - 292.86) / 2)


def _tb_key(e):
    if not e.has_xdata(TB_APP):
        return None
    return next((v for code, v in e.get_xdata(TB_APP) if code == 1000), None)


TB_APP = "ORACLE_TB"          # the xdata tag on the title block's editable texts


def title_block_text(key: str, info: dict, project: str) -> str:
    """What the title block shows for one of the engineer's fields ("title:0", "location", "drawn_by", "drawn_date" ...)."""
    info = info or {}
    if key.startswith("title:"):
        lines = _wrap((info.get("title") or project).upper(), 62)[:2]
        n = int(key.split(":")[1])
        return lines[n] if n < len(lines) else ""
    if key == "location":
        return (info.get("location") or "").upper()[:18]
    if key.endswith("_date"):
        return (info.get(key) or "")[:12]
    if key == "project_code":
        return (info.get(key) or "").upper()[:22]
    if key in ("drawn_by", "checked_by", "approved_by"):
        return (info.get(key) or "").upper()[:14]
    return None


def apply_title_block(path, info: dict, project: str) -> int:
    """Rewrites the engineer's fields in a finished drawing's title blocks, every sheet. Returns how many texts."""
    import ezdxf
    doc = ezdxf.readfile(path)
    n = 0
    for lay in doc.layouts:
        for t in lay.query("TEXT"):
            key = _tb_key(t)
            text = title_block_text(key, info, project) if key else None
            if text is not None:
                t.dxf.text = text
                n += 1
    doc.saveas(path)
    return n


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


def code_note(basis) -> list:
    """The design code note a drawing of a Eurocode 2 project carries (none for BS 8110: the office's general notes
    are written for it). The office's general notes stay exactly as the office wrote them; this note says what
    governs where they differ."""
    from ..codes import code_of
    if code_of(basis) == "aci318":
        fc, fy = getattr(basis, "fck", 25.0), getattr(basis, "fyk", 420.0)
        return [f"DESIGN CODE: designed and detailed to ACI 318-19 (SI units), factored loads to ACI 318-19 Table 5.3.1 "
                f"(1.2D + 1.6L, at least 1.4D). Concrete f'c = {fc:g} MPa (specified cylinder strength). All "
                f"reinforcement Grade {fy:g} deformed bars (fy = {fy:g} MPa, ASTM A615M / A706M), stirrups and ties "
                "included (marked Y). Development lengths and laps to ACI 318-19 Chapter 25 (tension laps Class B, "
                "1.3 ld; top bars ψt = 1.3), as dimensioned on this drawing. Where the general notes differ, this note "
                "governs."]
    if code_of(basis) != "ec2":
        return []
    fck = getattr(basis, "fck", 25.0)
    return [f"DESIGN CODE: designed and detailed to Eurocode 2 (EN 1992-1-1 with the UK National Annex), loads to "
            f"EN 1990 / EN 1991. Concrete C{fck:g}/{_cube(fck):g} (fck = {fck:g} MPa cylinder). All reinforcement B500 "
            f"(fyk = {getattr(basis, 'fyk', 500.0):g} MPa) to BS 4449, links included (marked Y). Anchorages and laps to "
            "EN 1992-1-1 section 8 (laps 1.5 lb,rqd, poor bond at the top of members), as dimensioned on this drawing. "
            "Where the general notes differ, this note governs."]


def lap_note() -> str:
    """Item 15 of the office's notes strip (its lap table) for the detailing run's code, in the office's layout. Under
    BS 8110 it is the office's own text exactly. Under Eurocode 2 (the engineer's decision, 2026-11-21) the same table
    from EN 1992-1-1 cl 8.7.3: l0 = 1.5 lb,rqd, horizontal bars taken in poor bond (η1 = 0.7, as the top of a
    member), vertical bars in good bond, for the project's concrete and steel (detailing.rules.lap)."""
    from .rules import _CODE, lap
    if _CODE["code"] == "aci318":
        fc, fy = _CODE["fck"], _CODE["fyk"]
        rows = "".join(f"       {d} mm Ø HORIZONTAL - {lap(d, fc, top_or_corner=True):<4} mm & VERTICAL - "
                       f"{lap(d, fc):<4} mm\\P" for d in (12, 16, 20, 25))
        return ("15. MINIMUM LAP LENGTHS OF REINFORCEMENT IN ACCORDANCE TO ACI 318-19 CL 25.5.2, CLASS B, 1.3 ld.\\P\\P"
                f"   SPECIFIED YIELD STRENGTH fy={fy:g} N/mm² (GRADE {fy:g})\\P\\P"
                f"   CONCRETE f'c={fc:g} N/mm²\\P\\P" + rows + "       ")
    if _CODE["code"] != "ec2":
        return OFFICE_LAP_NOTE
    fck, fyk = _CODE["fck"], _CODE["fyk"]
    rows = "".join(f"       {d} mm Ø HORIZONTAL - {lap(d, fck, top_or_corner=True):<4} mm & VERTICAL - "
                   f"{lap(d, fck):<4} mm\\P" for d in (12, 16, 20, 25))
    return ("15. MINIMUM LAP LENGTHS OF REINFORCEMENT IN ACCORDANCE TO EN 1992-1-1 CL 8.7.3 (UK NA), l0 = 1.5 lb,rqd.\\P\\P"
            f"   CHARACTERISTIC STRENGTH fyk={fyk:g} N/mm² (B500)\\P\\P"
            f"   CONCRETE CLASS C{fck:g}/{_cube(fck):g}  fck={fck:g} N/mm²\\P\\P" + rows + "       ")


# the office's item 15 as its template has it (BS 8110 projects keep it exactly)
OFFICE_LAP_NOTE = ("15. MINIMUM LAP LENGTHS OF REINFORCEMENT IN ACCORDANCE TO BS 8110. TABLE 3.27.\\P\\P   CHARACTERISTIC "
                   "STRENGTH fy=410 N/mm²\\P\\P   GRADE OF CONCRETE  fcu=25 N/mm2\\P\\P       12 mm Ø HORIZONTAL - 700  mm "
                   "& VERTICAL - 500  mm\\P       16 mm Ø HORIZONTAL - 900  mm & VERTICAL - 700  mm\\P       20 mm Ø "
                   "HORIZONTAL - 1200 mm & VERTICAL - 800  mm\\P       25 mm Ø HORIZONTAL - 1400 mm & VERTICAL - 1000 mm\\P"
                   "       ")


def _cube(fck: float) -> float:
    """The cube strength of a concrete class by its cylinder strength (EN 1992-1-1 Table 3.1)."""
    return {12: 15, 16: 20, 20: 25, 25: 30, 30: 37, 35: 45, 40: 50, 45: 55, 50: 60}.get(int(round(fck)), round(fck * 1.2))


def general_notes(basis, extra: Optional[list] = None) -> list:
    """A drawing's own notes. The office's general notes (materials, covers, laps, bar notation) are on its sheet
    template's notes strip and on the General Note sheet (S-002), so only what is particular to the drawing is
    added here (and, for a Eurocode 2 project, the design code note)."""
    return code_note(basis) + list(extra or [])
