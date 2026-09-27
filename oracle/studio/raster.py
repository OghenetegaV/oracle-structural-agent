"""Oracle Studio — Plan Images

Purpose:
    Draws one plan as a PNG: the architecture in greys (walls strongest), the structural grid in red with
    large, legible bubbles at both ends, and optionally a GA over it (columns, beams, slab panels with
    their labels). This is the picture Claude looks at, and the image export an engineer can share.

Role in Oracle:
    Presentation for the AI and for export. Pure drawing: it decides nothing.

Dependencies:
    Pillow; oracle.studio.sheet, oracle.studio.grid.

Consumers:
    oracle.studio.ai, oracle.studio.server (PNG export), tests.

Status:
    Oracle Studio.
"""

from __future__ import annotations

import io
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .grid import Grid
from .sheet import PlanView, Sheet

_STYLE = {                          # group -> (colour, width in px)
    "other": ((190, 190, 190), 1), "furniture": ((205, 205, 205), 1), "text": ((150, 150, 150), 1),
    "dimension": ((215, 215, 215), 1), "window": ((120, 150, 190), 1), "door": ((140, 140, 140), 1),
    "stair": ((60, 120, 60), 2), "column": ((0, 0, 0), 2), "wall": ((20, 20, 20), 2), "grid": None,
}
GRID_RED = (215, 40, 40)


def _font(size: int):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


class _Frame:
    """Plan-local mm -> image pixels (y flipped), with a margin for the grid bubbles."""

    def __init__(self, box_mm: tuple, long_side: int, margin_px: int):
        x0, y0, x1, y1 = box_mm
        w, h = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
        self.scale = (long_side - 2 * margin_px) / max(w, h)
        self.x0, self.y1, self.m = x0, y1, margin_px
        self.size = (int(w * self.scale) + 2 * margin_px, int(h * self.scale) + 2 * margin_px)

    def __call__(self, x: float, y: float) -> tuple:
        return (self.m + (x - self.x0) * self.scale, self.m + (self.y1 - y) * self.scale)


def render_plan(sheet: Sheet, plan: PlanView, grid: Grid, *, ga: Optional[dict] = None, long_side: int = 1568,
                title: Optional[str] = None, ghost_columns: Optional[list] = None, shift: tuple = (0.0, 0.0)) -> bytes:
    """PNG bytes. `shift` moves the plan's own linework onto the grid's frame (a plan drawn on another
    level's grid)."""
    w, h = sheet.local_size(plan)
    sx, sy = shift
    xs = [a.pos for a in grid.v] + [sx, w + sx]
    ys = [a.pos for a in grid.h] + [sy, h + sy]
    box = (min(xs), min(ys), max(xs), max(ys))
    bubble_mm = max(box[2] - box[0], box[3] - box[1]) * 0.028
    pad = bubble_mm * 3.2
    box = (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
    f = _Frame(box, long_side, 12)
    img = Image.new("RGB", f.size, "white")
    d = ImageDraw.Draw(img)
    lw = sheet.plan_linework(plan)

    if ga:                                                # slab panels under everything
        for s in ga.get("slabs", []):
            for i, j in s["bays"]:
                p0 = f(grid.v[i].pos, grid.h[j + 1].pos)
                p1 = f(grid.v[i + 1].pos, grid.h[j].pos)
                d.rectangle([p0, p1], fill=(222, 236, 250))

    for group, polylines in lw["groups"].items():
        style = _STYLE.get(group)
        if style is None:
            continue
        colour, width = style
        for flat in polylines:
            pts = [f(flat[k] + sx, flat[k + 1] + sy) for k in range(0, len(flat) - 1, 2)]
            if len(pts) >= 2:
                d.line(pts, fill=colour, width=width)

    room_font = _font(max(11, int(f.scale * 350)))
    for t in lw["texts"]:
        if t["g"] == "text" and len(t["t"]) >= 4 and sum(ch.isalpha() for ch in t["t"]) >= 4:
            d.text(f(t["x"] + sx, t["y"] + sy), t["t"], fill=(90, 90, 90), font=room_font)

    # grid with our own bubbles, so the labels Claude reads are exactly the ones Studio uses
    r_px = max(9, int(bubble_mm * f.scale / 2))
    label_font = _font(int(r_px * 1.15))
    top, bottom = box[3] - pad * 0.45, box[1] + pad * 0.45
    left, right = box[0] + pad * 0.45, box[2] - pad * 0.45
    for a in grid.v:
        p_top, p_bot = f(a.pos, top), f(a.pos, bottom)
        _dashed(d, p_top, p_bot, GRID_RED)
        for c in (p_top, p_bot):
            _bubble(d, c, r_px, a.label, label_font)
    for a in grid.h:
        p_l, p_r = f(left, a.pos), f(right, a.pos)
        _dashed(d, p_l, p_r, GRID_RED)
        for c in (p_l, p_r):
            _bubble(d, c, r_px, a.label, label_font)
    if ga is not None:
        _grid_dims(d, f, grid, f(0, top)[1] + r_px + 26, f(left, 0)[0] + r_px + 26, max(10, int(r_px * 0.75)))

    if ga:
        tag_font = _font(max(10, int(r_px * 0.8)))
        for b in ga.get("beams", []):
            d.line([f(*b["a"]), f(*b["b"])], fill=(20, 90, 200), width=max(3, int(f.scale * b["section"][0])))
        for b in ga.get("beams", []):
            mid = f((b["a"][0] + b["b"][0]) / 2, (b["a"][1] + b["b"][1]) / 2)
            _tag(d, mid, b["id"], tag_font, (20, 90, 200))
        for s in ga.get("slabs", []):
            _tag(d, f(*s["at"]), s["id"], tag_font, (60, 110, 170))
        for x, y in ghost_columns or []:
            c = f(x, y)
            half = max(4, int(f.scale * 150))
            d.rectangle([c[0] - half, c[1] - half, c[0] + half, c[1] + half], outline=(150, 150, 150), width=2)
        for c in ga.get("columns", []):
            dx, dy = c.get("offset") or (0, 0)
            p = f(c["x"] + dx, c["y"] + dy)
            hx, hy = max(5, int(f.scale * c["section"][0] / 2)), max(5, int(f.scale * c["section"][1] / 2))
            d.rectangle([p[0] - hx, p[1] - hy, p[0] + hx, p[1] + hy], fill=(30, 30, 30))
            d.text((p[0] + hx + 2, p[1] - hy - tag_font.size), c["id"], fill=(30, 30, 30), font=tag_font)

    if title:
        d.text((14, 8), title, fill=(30, 30, 30), font=_font(max(14, long_side // 60)))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _grid_dims(d, f, grid, y0, x0, size) -> None:
    """Dimension strings between grid lines, inside the bubbles: overall first, then bay by bay."""
    ink = (70, 76, 88)
    font = _font(size)
    xs = [f(a.pos, 0)[0] for a in grid.v]
    ys = [f(0, a.pos)[1] for a in grid.h]
    for k, (y, pts, vals) in enumerate(((y0, [xs[0], xs[-1]], [grid.v[-1].pos - grid.v[0].pos]),
                                        (y0 + size * 2.2, xs, [grid.v[i + 1].pos - grid.v[i].pos for i in range(len(xs) - 1)]))):
        d.line([(pts[0], y), (pts[-1], y)], fill=ink, width=1)
        for p in pts:
            d.line([(p - 4, y + 4), (p + 4, y - 4)], fill=ink, width=2)
        for a, b, v in zip(pts, pts[1:], vals):
            text = str(round(v))
            if abs(b - a) > font.getlength(text) + 6:
                d.text(((a + b) / 2, y - 3), text, fill=ink, font=font, anchor="mb")
    for k, (x, pts, vals) in enumerate(((x0, [ys[0], ys[-1]], [grid.h[-1].pos - grid.h[0].pos]),
                                        (x0 + size * 2.2, ys, [grid.h[j + 1].pos - grid.h[j].pos for j in range(len(ys) - 1)]))):
        d.line([(x, pts[0]), (x, pts[-1])], fill=ink, width=1)
        for p in pts:
            d.line([(x - 4, p + 4), (x + 4, p - 4)], fill=ink, width=2)
        for a, b, v in zip(pts, pts[1:], vals):
            text = str(round(v))
            if abs(b - a) > font.getlength(text) + 6:
                _vertical_text(d, (x - 3, (a + b) / 2), text, font, ink)


def _vertical_text(d, at, text, font, colour) -> None:
    w, h = int(font.getlength(text)) + 4, font.size + 4
    tile = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    ImageDraw.Draw(tile).text((w / 2, h), text, fill=colour, font=font, anchor="mb")
    tile = tile.rotate(90, expand=True)
    d._image.paste(tile, (int(at[0] - tile.width), int(at[1] - tile.height / 2)), tile)


def _dashed(d, a, b, colour, dash: float = 14.0, gap: float = 6.0, dot: bool = True) -> None:
    (x0, y0), (x1, y1) = a, b
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    if length == 0:
        return
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    t = 0.0
    while t < length:
        e = min(t + dash, length)
        d.line([(x0 + ux * t, y0 + uy * t), (x0 + ux * e, y0 + uy * e)], fill=colour, width=1)
        t = e + gap
        if dot and t < length:
            d.point((x0 + ux * t, y0 + uy * t), fill=colour)
            t += gap


def _bubble(d, c, r, label, font) -> None:
    d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill="white", outline=GRID_RED, width=2)
    d.text(c, label, fill=GRID_RED, font=font, anchor="mm")


def _tag(d, c, text, font, colour) -> None:
    box = d.textbbox(c, text, font=font, anchor="mm")
    d.rectangle([box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2], fill="white", outline=colour)
    d.text(c, text, fill=colour, font=font, anchor="mm")
