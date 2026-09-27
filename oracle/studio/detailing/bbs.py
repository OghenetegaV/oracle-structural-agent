"""Oracle Studio — Bar Bending Schedule (BS 8666:2005)

Purpose:
    The bar bending schedule for a detail drawing, in the BS 8666 table layout (member, bar mark, type and
    size, number of members, number of bars in each, total number, length of each bar, shape code, A to E),
    with the total mass of steel for each bar size: drawn on the drawing's last sheets, and written as a CSV
    for the office and the steel fixer.

Role in Oracle:
    Shared by all five detail drawings.

Dependencies:
    oracle.studio.detailing.rules, sheet.

Consumers:
    oracle.studio.detailing.*.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import csv
from pathlib import Path

from ezdxf.enums import TextEntityAlignment

from .rules import Register, designation

HEADERS = ("Member", "Bar mark", "Type & size", "No. of mbrs", "No. of bars in each", "Total no.", "Length of each bar (mm)",
           "Shape code", "A", "B", "C", "D", "E/r")
COL_W = (34, 13, 16, 13, 15, 13, 18, 12, 13, 13, 13, 10, 12)          # paper mm


def write_csv(register: Register, path: Path) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADERS)
        for b in register.bars:
            d = b.dims
            w.writerow([b.member, b.mark, designation(b.dia, b.kind), b.n_members, b.n_each, b.total, b.length, b.shape,
                        d.get("A", ""), d.get("B", ""), d.get("C", ""), d.get("D", ""), ""])
        w.writerow([])
        for dia, kg in register.total_mass().items():
            w.writerow(["Total mass", "", f"{dia} mm", "", "", "", f"{kg} kg"])
    return path


def draw_schedule(dwg, register: Register, title: str = "BAR BENDING SCHEDULE") -> None:
    """The schedule as a table on the drawing, continuing onto further sheets as needed."""
    s = 1                                  # the table is drawn at the sheet scale (1:1 on paper)
    rows_per_block = 60
    row_h = 5.0
    width = sum(COL_W)
    bars = register.bars
    for start in range(0, max(len(bars), 1), rows_per_block):
        chunk = bars[start:start + rows_per_block]
        h_local = (len(chunk) + 3) * row_h * dwg.scale
        view = dwg.place(width * dwg.scale, h_local + 14 * dwg.scale, dwg.scale)
        top = h_local + 10 * dwg.scale
        x0 = 0.0
        L = "S-DETL-TTLB-THIN"
        view.text(title + (" (continued)" if start else ""), width * dwg.scale / 2, top + 4 * dwg.scale, 4.0)
        ys = [top - k * row_h * dwg.scale for k in range(len(chunk) + 2)]
        # header
        view.rect(x0, ys[1], width * dwg.scale, ys[0], "S-DETL-TTLB")
        x = x0
        for head, w in zip(HEADERS, COL_W):
            view.text(head, x + w * dwg.scale / 2, (ys[0] + ys[1]) / 2, 1.6)
            x += w * dwg.scale
        for k, b in enumerate(chunk):
            y_top, y_bot = ys[k + 1], ys[k + 1] - row_h * dwg.scale
            view.line((x0, y_bot), (width * dwg.scale, y_bot), L)
            d = b.dims
            cells = (b.member, b.mark, designation(b.dia, b.kind), b.n_members, b.n_each, b.total, b.length, b.shape,
                     d.get("A", ""), d.get("B", ""), d.get("C", ""), d.get("D", ""), "")
            x = x0
            for v, w in zip(cells, COL_W):
                view.text(str(v), x + w * dwg.scale / 2, (y_top + y_bot) / 2, 2.0)
                x += w * dwg.scale
        bottom = ys[len(chunk) + 1]
        x = x0
        for w in COL_W:
            view.line((x, ys[0]), (x, bottom), L)
            x += w * dwg.scale
        view.line((x, ys[0]), (x, bottom), L)
        if start + rows_per_block >= len(bars):
            masses = register.total_mass()
            txt = "TOTAL MASS:  " + "   ".join(f"{designation(dia)} {kg:,.1f} kg" for dia, kg in masses.items())
            txt += f"   ALL {sum(masses.values()):,.1f} kg"
            view.text(txt, x0, bottom - 5 * dwg.scale, 2.5, TextEntityAlignment.MIDDLE_LEFT)
        dwg.break_row()
