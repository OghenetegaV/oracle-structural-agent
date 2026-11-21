"""Oracle Studio — Starter Pages (Drawing List and General Note)

Purpose:
    The first two sheets of the drawing set, as the office sets them out (its sample
    "drawing-list-and-starter-page"): the DRAWING LIST, a table of every drawing in the set with its sheets in the
    office's table (ITEM, DESCRIPTION, DRAWING CODE, SHEET NO., TOTAL), and the GENERAL NOTE, which is the office's
    own general notes copied exactly, entity for entity, from its drawing (templates/general_notes.dxf). Both on the
    office's A3 sheet.

Role in Oracle:
    Made last on the Details step, once every drawing and its sheet count is known.

Dependencies:
    oracle.studio.detailing.sheet; ezdxf (the importer).

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import Matrix44

from .sheet import Drawing

NOTES = Path(__file__).resolve().parent / "templates" / "general_notes.dxf"

# the office's drawing list table, model mm from its top left corner (its 1:100 on A3)
COLS = (0.0, 1864.39, 20772.24, 26097.84, 28908.77)
HEAD = 1028.99
FIRST_ROW = 874.52
ROW = 797.32
ROW_TEXT = 300.0
HEAD_TEXT = 350.0


def _stylus(text: str) -> str:
    return "{\\fStylus BT|b0|i0|c0|p34;" + text + "}"


from types import SimpleNamespace


def detail_starter(project, entries: list, out_dir, number: str = "S-001") -> dict:
    """The drawing list and general note. `entries`: [(description, drawing code, sheets)] of the other drawings,
    in the order of the set."""
    dwg = Drawing("Drawing list", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50)
    dwg.sheet_titles = {1: "DRAWING LIST", 2: "GENERAL NOTE"}
    rows = [("DRAWING LIST", f"{number}", 1), ("GENERAL NOTE", f"{number}", 1)] + list(entries)
    W, _H = dwg._sheet_size()
    # sheet 1: the title over it and the drawing list, as the office draws it
    height = HEAD + FIRST_ROW + ROW * (len(rows) - 1) + ROW
    v = dwg.place(COLS[-1] + 400, height + 3500, 50)
    title = v.d.msp.add_mtext("STARTER PAGES", dxfattribs={"layer": "G-ANNO-TEXT", "char_height": 2000.0, "style": "Arial_B",
                                                            "color": 3, "attachment_point": 1})
    title.set_location(v.p(COLS[-1] / 2 - 9000, height + 3300))
    _table(v, rows, height)
    # sheet 2: the office's general notes, exactly as drawn, at the middle of the sheet
    dwg._new_sheet(50)
    sh = dwg.sheets[-1]
    sh["views"] += 1
    Wm, Hm = dwg._sheet_size()
    _import_notes(dwg, (sh["ox"] + Wm / 2, Hm / 2))
    from .sheet import code_note
    note = code_note(SimpleNamespace(**(getattr(project, "basis", None) or {})) if getattr(project, "basis", None) else None)
    if note:                                        # under the office's notes, never in them
        t = dwg.msp.add_mtext(note[0], dxfattribs={"layer": "G-ANNO-TEXT", "char_height": 120.0, "style": "Standard",
                                                   "color": 1, "attachment_point": 7, "width": Wm * 0.8})
        t.set_location((sh["ox"] + Wm * 0.1, Hm * 0.06))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Drawing list and general note.dxf"
    dwg.finish(path)
    return {"dxf": path, "csv": None, "sheets": len(dwg.sheets), "bars": 0, "mass": {}, "notes": [],
            "rows": [{"item": n, "description": d, "code": c, "sheets": s} for n, (d, c, s) in enumerate(rows, start=1)]}


def _table(v, rows, height) -> None:
    """ITEM | DESCRIPTION | DRAWING CODE | SHEET NO., a row a drawing, then the TOTAL: the office's table."""
    top = height
    thick = {"layer": "0", "lineweight": 30}
    thin = {"layer": "text"}
    x = [c for c in COLS]
    msp = v.d.msp

    def line(a, b, attrs):
        msp.add_line(v.p(*a), v.p(*b), dxfattribs=attrs)
    line((x[0], top), (x[-1], top), thick)
    line((x[0], top - HEAD), (x[-1], top - HEAD), thick)
    for label, cx in (("ITEM", 495.94), ("DESCRIPTION", 10374.44), ("DRAWING CODE", 21401.58), ("SHEET NO.", 26406.62)):
        t = msp.add_text(label, height=HEAD_TEXT, dxfattribs={"layer": "text", "style": "Standard", "width": 0.8, "color": 7})
        t.set_placement(v.p(cx, top - 714.57), align=TextEntityAlignment.LEFT)
    y = top - HEAD
    total = 0
    for n, (desc, code, sheets) in enumerate(rows, start=1):
        row_h = FIRST_ROW if n == 1 else ROW
        for text, cx, drop in ((str(n), 869.6, 292.1), (desc.upper(), 2358.85, 358.6), (code, 21372.2, 358.6),
                               (str(sheets), 27327.05, 358.6)):
            m = msp.add_mtext(_stylus(text), dxfattribs={"layer": "text", "char_height": ROW_TEXT, "style": "Standard",
                                                         "attachment_point": 1})
            m.set_location(v.p(cx, y - drop))
        y -= row_h
        line((x[0], y), (x[-1], y), thin)
        total += int(sheets)
    # the total
    for text, cx in (("TOTAL", 21308.89), (str(total), 27327.05)):
        m = msp.add_mtext(_stylus(text), dxfattribs={"layer": "text", "char_height": ROW_TEXT, "style": "Standard",
                                                     "attachment_point": 1})
        m.set_location(v.p(cx, y - 180.0))
    y -= ROW
    line((x[0], y), (x[-1], y), thick)
    for cx in x:
        line((cx, top), (cx, y), thick)


def _import_notes(dwg, centre) -> None:
    """The office's general notes, entity for entity, centred at `centre` in the model."""
    from ezdxf.addons import Importer
    src = ezdxf.readfile(NOTES)
    before = {e.dxf.handle for e in dwg.msp}
    imp = Importer(src, dwg.doc)
    imp.import_modelspace()
    imp.finalize()
    m = Matrix44.translate(centre[0], centre[1], 0)
    for e in dwg.msp:
        if e.dxf.handle not in before:
            e.transform(m)
