"""Oracle Studio — Sketches for the Calculation Sheets

Purpose:
    The engineer's sketches beside each calculation, drawn to scale from the design's own numbers: a key plan of each
    framing level (grid, columns and beams with their marks); for a beam its elevation (supports, span) with the
    bending moment envelope and the shear force from the STAAD.Pro analysis; for a column its section with the bars
    and its axial load and moments; for a slab panel its plan with the spans, the bars each way and the moments; for a
    pad its plan and section with the column, the load and the ground pressure; for a stair flight its profile with
    the span and supports.

Role in Oracle:
    Drawn by oracle.studio.calcsheets into the Calculations column of the sheets.

Dependencies:
    matplotlib (the sheet's axes, in millimetres with y down the page).

Consumers:
    oracle.studio.calcsheets.

Status:
    Oracle Studio.

Migration/Notes:
    Every function draws into a box (x0, y0, w, h) of the page, in page millimetres, y downwards. Sagging moments are
    drawn below the beam (on the tension side), hogging above, as engineers draw them.
"""

from __future__ import annotations

import math

INK, GREY, LIGHT, BLUE, RED, GREEN = "#111111", "#666666", "#e9edf3", "#2c5aa0", "#b42318", "#1d7a4a"
LW = 0.5
F = 6.5                     # pt, sketch text


def _t(ax, x, y, s, size=F, colour=INK, ha="center", va="center", bold=False, rot=0):
    ax.text(x, y, s, fontsize=size, color=colour, ha=ha, va=va, fontweight="bold" if bold else "normal",
            rotation=rot, family="STIXGeneral")


def _line(ax, pts, colour=INK, lw=LW, dash=None):
    xs, ys = zip(*pts)
    ax.plot(xs, ys, color=colour, lw=lw, linestyle=dash or "-", solid_capstyle="butt")


def _fill(ax, pts, colour, alpha=1.0, edge=None):
    from matplotlib.patches import Polygon
    ax.add_patch(Polygon(pts, closed=True, fc=colour, ec=edge or "none", lw=LW, alpha=alpha))


def _arrow(ax, a, b, colour=INK, lw=LW, head=1.2):
    ax.annotate("", xy=b, xytext=a, arrowprops=dict(arrowstyle=f"-|>,head_length={head * 0.35},head_width={head * 0.18}",
                                                    color=colour, lw=lw, shrinkA=0, shrinkB=0))


def _dim(ax, a, b, off, text, vertical=False):
    """A dimension line with ticks and its figure, `off` mm from the line a–b."""
    (x1, y1), (x2, y2) = a, b
    if vertical:
        x = x1 + off
        _line(ax, [(x1, y1), (x, y1)], GREY, 0.25)
        _line(ax, [(x2, y2), (x, y2)], GREY, 0.25)
        _line(ax, [(x, y1), (x, y2)], INK, 0.35)
        for y in (y1, y2):
            _line(ax, [(x - 0.8, y + 0.8), (x + 0.8, y - 0.8)], INK, 0.5)
        _t(ax, x + (1.6 if off > 0 else -1.6), (y1 + y2) / 2, text, F, ha="left" if off > 0 else "right", rot=0)
    else:
        y = y1 + off
        _line(ax, [(x1, y1), (x1, y)], GREY, 0.25)
        _line(ax, [(x2, y2), (x2, y)], GREY, 0.25)
        _line(ax, [(x1, y), (x2, y)], INK, 0.35)
        for x in (x1, x2):
            _line(ax, [(x - 0.8, y + 0.8), (x + 0.8, y - 0.8)], INK, 0.5)
        _t(ax, (x1 + x2) / 2, y + (1.6 if off > 0 else -1.6), text, F, va="top" if off > 0 else "bottom")


def _pin(ax, x, y, size=2.6):
    _fill(ax, [(x, y), (x - size * 0.7, y + size), (x + size * 0.7, y + size)], "white", edge=INK)
    _line(ax, [(x - size, y + size), (x + size, y + size)], INK, LW)
    for k in range(4):
        xx = x - size + k * size * 0.6
        _line(ax, [(xx, y + size), (xx - 0.8, y + size + 0.9)], INK, 0.3)


def _frame(ax, x0, y0, w, h, title=None):
    from matplotlib.patches import Rectangle
    ax.add_patch(Rectangle((x0, y0), w, h, fill=False, lw=0.3, ec="#9aa3ad", linestyle=(0, (2, 1.5))))
    if title:
        _t(ax, x0 + 1.5, y0 + 1.8, title, F - 0.5, GREY, ha="left", va="top")


# --- beams --------------------------------------------------------------------------------------------------------

def _fixed(ax, x, y, side, size=3.2):
    """A fixed end (a built-in root): the wall hatched on its outer side."""
    _line(ax, [(x, y - size), (x, y + size)], INK, 0.9)
    for k in range(5):
        yy = y - size + k * size * 0.5
        _line(ax, [(x, yy), (x + side * 1.2, yy + 1.2)], INK, 0.3)


def beam(ax, x0, y0, w, h, b: dict) -> None:
    """A beam as analysed: its ends (a pin where the moment is released, a support with the beam carrying on where it
    is continuous, a built-in root and a free end for a cantilever), its span, the bending moment envelope and the
    shear (kNm, kN), from STAAD's results."""
    _frame(ax, x0, y0, w, h, "Analysis: ULS envelope (STAAD.Pro)")
    span = b["span"] / 1000.0
    xa, xb = x0 + 16, x0 + w - 16
    sx = (xb - xa) / max(span, 0.01)
    yb = y0 + 9.0
    _line(ax, [(xa, yb), (xb, yb)], INK, 1.6)
    env = b.get("envelope") or [[x, m, m] for x, m in (b.get("diagram") or [])]
    ends = []
    if b.get("cantilever") and env:
        root_a = abs(env[0][2]) >= abs(env[-1][2])
        ends = ["fixed", "free"] if root_a else ["free", "fixed"]
    else:
        ends = ["cont" if b.get("cont_a") else "pin", "cont" if b.get("cont_b") else "pin"]
    for x, kind, side in ((xa, ends[0], -1), (xb, ends[1], 1)):
        if kind == "pin":
            _pin(ax, x, yb + 0.9)
        elif kind == "cont":
            _pin(ax, x, yb + 0.9)
            _line(ax, [(x, yb), (x + side * 7, yb)], INK, 1.0, dash=(0, (2, 1.2)))
        elif kind == "fixed":
            _fixed(ax, x, yb, side)
    _t(ax, xa, yb - 3.0, b["from"], F, bold=True)
    _t(ax, xb, yb - 3.0, b["to"], F, bold=True)
    _dim(ax, (xa, yb + 4.0), (xb, yb + 4.0), 1.6, f"$L = {span:.2f}$ m")
    if env:
        top = max(max(e[1] for e in env), 0.0)
        bot = min(min(e[2] for e in env), 0.0)
        amp = 7.5
        scale = amp / max(top, -bot, 1e-6)
        ym = y0 + 18.0 + (amp if bot < -0.05 else 1.0)        # room above the axis for hogging
        _line(ax, [(xa, ym), (xb, ym)], INK, 0.4)
        sag = [(xa + e[0] * sx, ym + max(e[1], 0) * scale) for e in env]       # sagging below the axis
        hog = [(xa + e[0] * sx, ym + min(e[2], 0) * scale) for e in env]       # hogging above
        _fill(ax, [(xa, ym)] + sag + [(xb, ym)], "#dbe6f5", edge=BLUE)
        _fill(ax, [(xa, ym)] + hog + [(xb, ym)], "#f6dede", edge=RED)
        i = max(range(len(env)), key=lambda k: env[k][1])
        if env[i][1] > 0.05:
            _t(ax, xa + env[i][0] * sx, ym + env[i][1] * scale + 1.2, f"{env[i][1]:.1f}", F, BLUE, va="top")
        for k in (0, len(env) - 1):
            if env[k][2] < -0.05:
                _t(ax, xa + env[k][0] * sx + (1.5 if k == 0 else -1.5), ym + env[k][2] * scale - 0.6, f"{env[k][2]:.1f}",
                   F, RED, ha="left" if k == 0 else "right", va="bottom")
        _t(ax, x0 + 2, ym, "$M$ (kNm)", F - 0.5, GREY, ha="left")
        y_next = ym + (amp if top > 0.05 else 1.0) + 5.0
    else:
        y_next = y0 + 24.0
    sh = b.get("shear")
    if sh:
        vmax = max(abs(v) for _x, v in sh) or 1.0
        scale = 5.0 / vmax
        yv = y_next + 5.0
        _line(ax, [(xa, yv), (xb, yv)], INK, 0.4)
        pts = [(xa + x * sx, yv - v * scale) for x, v in sh]
        _fill(ax, [(xa, yv)] + pts + [(xb, yv)], "#e7f2ea", edge=GREEN)
        for x_, v_, ha in ((sh[0][0], sh[0][1], "left"), (sh[-1][0], sh[-1][1], "right")):
            if abs(v_) > 0.05:
                _t(ax, xa + x_ * sx + (1.5 if ha == "left" else -1.5), yv - v_ * scale + (-0.6 if v_ > 0 else 0.6),
                   f"{abs(v_):.1f}", F, GREEN, ha=ha, va="bottom" if v_ > 0 else "top")
        _t(ax, x0 + 2, yv, "$V$ (kN)", F - 0.5, GREY, ha="left")


def beam_height(b: dict) -> float:
    """The sketch's height for a beam: the elevation, the moments, and the shear where STAAD gave it."""
    env = b.get("envelope") or [[x, m, m] for x, m in (b.get("diagram") or [])]
    hog = env and min(e[2] for e in env) < -0.05
    sag = env and max(e[1] for e in env) > 0.05
    h = 18.0 + (7.5 if hog else 1.0) + (7.5 if sag else 1.0) + 6.0
    return h + (13.0 if b.get("shear") else 0.0)


# --- columns ------------------------------------------------------------------------------------------------------

def column(ax, x0, y0, w, h, c: dict, cover: float, link: str = "R") -> None:
    """A column's section with its bars and links, and the forces on it."""
    from .detailing.column import _faces
    from .detailing.rebar3d import column_positions, corner_inset
    _frame(ax, x0, y0, w, h, "Section and design forces")
    bx, by = c["section"]
    s = min((h - 14) / max(by, bx), 0.11)
    cx, cy = x0 + 26, y0 + h / 2 + 1.5
    from matplotlib.patches import Circle, FancyBboxPatch, Rectangle
    ax.add_patch(Rectangle((cx - bx * s / 2, cy - by * s / 2), bx * s, by * s, fc=LIGHT, ec=INK, lw=0.6))
    bars = c.get("bars") or {}
    n, dia = int(bars.get("n") or 4), int(bars.get("dia") or 16)
    ld = int((c.get("links") or {}).get("dia") or 10)
    inset = cover + ld / 2
    ax.add_patch(FancyBboxPatch((cx - (bx / 2 - inset) * s, cy - (by / 2 - inset) * s), (bx - 2 * inset) * s,
                                (by - 2 * inset) * s, boxstyle=f"round,pad=0,rounding_size={2 * ld * s}", fill=False,
                                ec=INK, lw=0.4))
    for px, py in column_positions(n, bx, by, cover + ld + dia / 2, _faces, corner_inset(cover, ld, dia)):
        ax.add_patch(Circle((cx + px * s, cy - py * s), max(dia / 2 * s, 0.45), fc=INK, ec=INK, lw=0.2))
    _dim(ax, (cx - bx * s / 2, cy + by * s / 2), (cx + bx * s / 2, cy + by * s / 2), 2.4, f"{bx}")
    _dim(ax, (cx + bx * s / 2, cy - by * s / 2), (cx + bx * s / 2, cy + by * s / 2), 2.4, f"{by}", vertical=True)
    f = c.get("forces") or {}
    tx = x0 + 58
    _t(ax, tx, y0 + 4.5, f"{_bars(c.get('bars'))}, {link}{ld}" + (f" @ {int(c['links']['spacing'])}" if c.get("links") else ""),
       F + 0.5, ha="left", bold=True)
    _t(ax, tx, y0 + 9, "Design forces (ULS)", F, GREY, ha="left")
    _t(ax, tx, y0 + 14, f"$N = {f.get('N', 0):g}$ kN", F + 0.5, ha="left")
    _t(ax, tx, y0 + 19.5, f"$M_x = {f.get('Mx', 0):g}$ kNm", F + 0.5, ha="left")
    _t(ax, tx, y0 + 25, f"$M_y = {f.get('My', 0):g}$ kNm", F + 0.5, ha="left")
    _t(ax, tx, y0 + 30.5, f"$l_o = {c.get('length', 0):,}$ mm" + (" (slender)" if c.get("slender") else " (short)"),
       F + 0.5, ha="left")
    # the load on the column, as an elevation stick
    ex = x0 + w - 14
    _line(ax, [(ex, y0 + 10), (ex, y0 + h - 6)], INK, 1.4)
    _arrow(ax, (ex, y0 + 3.5), (ex, y0 + 9.5), RED, 0.7, 1.4)
    _t(ax, ex + 1.5, y0 + 5, "$N$", F, RED, ha="left")
    _pin(ax, ex, y0 + h - 6)


def _bars(b) -> str:
    return (b or {}).get("text", "") if isinstance(b, dict) else ""


# --- slabs --------------------------------------------------------------------------------------------------------

def slab(ax, x0, y0, w, h, p: dict) -> None:
    """A slab panel in plan: its spans, the bars each way and the design moments."""
    _frame(ax, x0, y0, w, h, "Panel (plan)")
    lx, ly = p["lx"], p["ly"]
    s = min((w - 82) / max(lx, ly), (h - 14) / min(lx, ly)) if lx and ly else 0.01
    # the short span across the page
    W, H = max(lx, ly) * s, min(lx, ly) * s
    px, py = x0 + 10, y0 + (h - H) / 2 + 1
    from matplotlib.patches import Rectangle
    ax.add_patch(Rectangle((px, py), W, H, fc=LIGHT, ec=INK, lw=0.9))
    _dim(ax, (px, py + H), (px + W, py + H), 2.6, f"$l_y = {max(lx, ly) / 1000:.2f}$ m")
    _dim(ax, (px + W, py), (px + W, py + H), 2.6, f"$l_x = {min(lx, ly) / 1000:.2f}$ m", vertical=True)
    # the bars: B1 across the short span, B2 along the long
    _arrow(ax, (px + W * 0.3, py + H - 1.5), (px + W * 0.3, py + 1.5), BLUE, 0.6)
    _arrow(ax, (px + W * 0.3, py + 1.5), (px + W * 0.3, py + H - 1.5), BLUE, 0.6)
    _arrow(ax, (px + 2, py + H * 0.7), (px + W - 2, py + H * 0.7), GREEN, 0.6)
    _arrow(ax, (px + W - 2, py + H * 0.7), (px + 2, py + H * 0.7), GREEN, 0.6)
    tx = x0 + w - 46
    _t(ax, tx, y0 + 5.5, f"B1 (across $l_x$): {p.get('b1', '')}", F + 0.5, BLUE, ha="left", bold=True)
    _t(ax, tx, y0 + 10.5, f"B2 (along $l_y$): {p.get('b2', '')}", F + 0.5, GREEN, ha="left", bold=True)
    _t(ax, tx, y0 + 16, f"$h = {p['h']}$ mm, {p.get('use') or ''}, $n = {p.get('n', 0):g}$ kN/m²", F, ha="left")
    _t(ax, tx, y0 + 21.5, f"$m_{{sx}} = {p.get('msx', 0):g}$, $m_{{sy}} = {p.get('msy', 0):g}$ kNm/m", F, ha="left")
    case = p.get("case")
    _t(ax, tx, y0 + 27, ("one-way" if case == "1-way" else "STAAD plates" if p.get("method") == "plates" and p.get("code") == "aci318"
        else f"Table 3.14 case {case}") +
       (", STAAD plates" if p.get("method") not in (None, "coefficients") and p.get("code") != "aci318" else ""),
       F, GREY, ha="left")


# --- pads ---------------------------------------------------------------------------------------------------------

def pad(ax, x0, y0, w, h, f: dict, col: tuple = (225, 225)) -> None:
    """A pad: plan with the column, and section with the load and the ground pressure."""
    _frame(ax, x0, y0, w, h, "Plan and section")
    B = float(f.get("B") or 1000)
    try:
        Ly = float(str(f.get("size", "")).split("×")[1])
    except (IndexError, ValueError):
        Ly = B
    s = min((h - 17) / max(B, Ly), 0.03)
    from matplotlib.patches import Rectangle
    # plan
    cx, cy = x0 + 20, y0 + h / 2 - 1
    ax.add_patch(Rectangle((cx - B * s / 2, cy - Ly * s / 2), B * s, Ly * s, fc=LIGHT, ec=INK, lw=0.7))
    ax.add_patch(Rectangle((cx - col[0] * s / 2, cy - col[1] * s / 2), col[0] * s, col[1] * s, fc="#9aa3ad", ec=INK, lw=0.4))
    _dim(ax, (cx - B * s / 2, cy + Ly * s / 2), (cx + B * s / 2, cy + Ly * s / 2), 2.4, f"{B:.0f}")
    _dim(ax, (cx + B * s / 2, cy - Ly * s / 2), (cx + B * s / 2, cy + Ly * s / 2), 2.4, f"{Ly:.0f}", vertical=True)
    # section
    hh = float(f.get("h") or 300) * s
    sx0, sy = x0 + 58, y0 + h - 12
    ax.add_patch(Rectangle((sx0, sy - hh), B * s, hh, fc=LIGHT, ec=INK, lw=0.7))
    ax.add_patch(Rectangle((sx0 + (B - col[0]) * s / 2, sy - hh - 9), col[0] * s, 9, fc="#9aa3ad", ec=INK, lw=0.4))
    _arrow(ax, (sx0 + B * s / 2, y0 + 4), (sx0 + B * s / 2, sy - hh - 9.6), RED, 0.7, 1.4)
    _t(ax, sx0 + B * s / 2 + 1.6, y0 + 6, f"$N = {f.get('gk', 0):g} + {f.get('qk', 0):g}$ kN (service)", F, RED, ha="left")
    for k in range(7):
        xx = sx0 + B * s * (k + 0.5) / 7
        _arrow(ax, (xx, sy + 4.5), (xx, sy + 0.4), BLUE, 0.4, 0.9)
    _t(ax, sx0 + B * s + 2, sy + 4.0, f"$p = {f.get('p_serv', 0):g}$ kN/m²", F, BLUE, ha="left")
    _dim(ax, (sx0 + B * s, sy - hh), (sx0 + B * s, sy), 2.0, f"$h = {f.get('h', 0)}$", vertical=True)


# --- stairs -------------------------------------------------------------------------------------------------------

def flight(ax, x0, y0, w, h, st: dict, fl: dict) -> None:
    """A flight in profile, with its span and supports as designed."""
    _frame(ax, x0, y0, w, h, f"Flight {fl['n']} (section)")
    n = int(fl.get("risers") or 9)
    R, G = float(st.get("R") or 170), float(st.get("G") or 300)
    L = float(fl.get("L") or (n - 1) * G)
    run = (n - 1) * G
    s = min((w - 30) / max(L, run + 600), (h - 14) / (n * R))
    xa, yb = x0 + 14, y0 + h - 7
    land = max((L - run) / 2, 0.0)
    pts = [(xa, yb)]
    x, y = xa + land * s, yb
    pts.append((x, y))
    for i in range(n):
        y -= R * s
        pts.append((x, y))
        if i < n - 1:
            x += G * s
            pts.append((x, y))
    pts.append((x + land * s, y))
    _line(ax, pts, INK, 0.7)
    t = float(st.get("waist") or 150) * s / math.cos(math.atan2(R, G))
    _line(ax, [(xa + land * s, yb + t * 0.7), (x, y + t * 0.7)], INK, 0.5)
    _pin(ax, xa, yb + 0.5)
    _pin(ax, x + land * s, y + 0.5)
    _dim(ax, (xa, yb + 4), (x + land * s, yb + 4), 1.8, f"$L = {L:,.0f}$ mm")
    _t(ax, x0 + w - 2, y0 + 6, f"{n} risers × {R:.1f}, going {G:.0f}", F, GREY, ha="right")
    _t(ax, x0 + w - 2, y0 + 10.5, f"waist {st.get('waist')} mm, $M = {fl.get('M', 0):g}$ kNm/m", F, GREY, ha="right")


# --- the key plan ---------------------------------------------------------------------------------------------------

def key_plan(ax, x0, y0, w, h, grid, level: dict, columns: list, beams: list) -> None:
    """A framing level in plan: the grid with its bubbles, the columns and the beams with their marks."""
    _frame(ax, x0, y0, w, h)
    pts = [(c["x"], c["y"]) for c in columns] + [tuple(b["a"]) for b in beams] + [tuple(b["b"]) for b in beams]
    if not pts:
        pts = [(a.pos, 0) for a in grid.v] + [(0, a.pos) for a in grid.h]
    X0, X1 = min(p[0] for p in pts), max(p[0] for p in pts)
    Y0, Y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    s = min((w - 20) / max(X1 - X0, 1), (h - 20) / max(Y1 - Y0, 1))
    ox = x0 + (w - (X1 - X0) * s) / 2
    oy = y0 + (h - (Y1 - Y0) * s) / 2

    def P(x, y):
        return ox + (x - X0) * s, oy + (Y1 - y) * s
    for a in [a for a in grid.v if X0 - 1 <= a.pos <= X1 + 1]:
        p1, p2 = P(a.pos, Y1), P(a.pos, Y0)
        _line(ax, [(p1[0], p1[1] - 4), (p2[0], p2[1] + 2)], "#c0392b", 0.25, dash=(0, (4, 1.5, 1, 1.5)))
        _t(ax, p1[0], p1[1] - 6, a.label, F - 0.5, "#c0392b", bold=True)
    for a in [a for a in grid.h if Y0 - 1 <= a.pos <= Y1 + 1]:
        p1, p2 = P(X0, a.pos), P(X1, a.pos)
        _line(ax, [(p1[0] - 4, p1[1]), (p2[0] + 2, p2[1])], "#c0392b", 0.25, dash=(0, (4, 1.5, 1, 1.5)))
        _t(ax, p1[0] - 6, p1[1], a.label, F - 0.5, "#c0392b", bold=True)
    small = s * 5000 < 14                                 # a 5 m bay under 14 mm: marks on every other beam only
    for k, b in enumerate(beams):
        (ax_, ay), (bx_, by_) = b["a"], b["b"]
        p, q = P(ax_, ay), P(bx_, by_)
        _line(ax, [p, q], BLUE, 1.0)
        if not small or k % 2 == 0:
            vert = abs(p[0] - q[0]) < 0.1
            _t(ax, (p[0] + q[0]) / 2 + (1.2 if vert else 0), (p[1] + q[1]) / 2 - (0 if vert else 1.2), b["id"], F - 1.3, BLUE,
               ha="left" if vert else "center", va="center" if vert else "bottom", rot=90 if vert else 0)
    from matplotlib.patches import Rectangle
    for c in columns:
        x, y = c["x"] + (c.get("offset") or [0, 0])[0], c["y"] + (c.get("offset") or [0, 0])[1]
        cx, cy = P(x, y)
        sx, sy = max(c["section"][0] * s, 1.2), max(c["section"][1] * s, 1.2)
        ax.add_patch(Rectangle((cx - sx / 2, cy - sy / 2), sx, sy, fc=INK, ec=INK, lw=0.2))
        if not small:
            _t(ax, cx + sx / 2 + 0.6, cy + sy / 2 + 0.4, c["id"], F - 1.5, INK, ha="left", va="top")
