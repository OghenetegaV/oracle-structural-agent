"""Oracle Studio — Beam Details

Purpose:
    The beam detail drawing: an elevation of every continuous beam (each run of beams along one grid line at
    one floor) with its bars and links, cross-sections at the supports and at midspan, and the bar bending
    schedule. The rules are those of the beam-detailing skill (oracle/studio/skills/beam-detailing/SKILL.md):
    continuous corner bars lapped at midspan, extra top bars over the supports to 0.25 x clear span, bottom
    bars over each clear span overlapping at interior supports and turned up at the ends, closed links at the
    design spacing near the supports and the nominal spacing between.

Role in Oracle:
    One of Studio's five detail drawings. Reads the BS 8110 design from oracle.studio.design.

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs; oracle.studio.bs8110.

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ezdxf.enums import TextEntityAlignment

from ..bs8110 import LINK_DIA, area, beam_bars
from .bbs import write_csv
from .rules import Register, lap, up25
from .sheet import Drawing, general_notes
from .style import BEAM_SIZE, UNIT_WEIGHT

MAX_ELEV_M = 27.0            # the longest run drawn as one elevation at 1:50 on an A1 sheet


@dataclass
class Span:
    beam: dict               # the designed beam (oracle.studio.design)
    a: tuple                 # grid node indices, low end
    b: tuple
    x0: float = 0.0          # position of the low node along the line, mm
    x1: float = 0.0
    top_a: dict = field(default_factory=dict)      # design top bars / required area at the low end
    top_b: dict = field(default_factory=dict)
    req_a: float = 0.0
    req_b: float = 0.0


def beam_lines(project, level_result: dict) -> list:
    """The level's designed beams grouped into continuous runs along each grid line, low end to high end."""
    g = project.grid
    spans = []
    for bm in level_result["beams"]:
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        flip = (a[1] > b[1]) if a[0] == b[0] else (a[0] > b[0])
        if flip:
            a, b = b, a
        s = Span(bm, a, b)
        ts, te = bm.get("top_start") or {}, bm.get("top_end") or {}
        rs, re_ = bm.get("as_req", {}).get("start", 0), bm.get("as_req", {}).get("end", 0)
        s.top_a, s.top_b, s.req_a, s.req_b = (te, ts, re_, rs) if flip else (ts, te, rs, re_)
        spans.append(s)
    groups: dict = {}
    for s in spans:
        key = ("V", s.a[0]) if s.a[0] == s.b[0] else ("H", s.a[1])
        groups.setdefault(key, []).append(s)
    lines = []
    for (orient, axis), items in groups.items():
        pos = (lambda n: g.h[n[1]].pos) if orient == "V" else (lambda n: g.v[n[0]].pos)
        items.sort(key=lambda s: pos(s.a))
        run = []
        for s in items:
            if run and run[-1].b != s.a:
                lines.append((orient, axis, run))
                run = []
            run.append(s)
        if run:
            lines.append((orient, axis, run))
    for orient, axis, run in lines:
        pos = (lambda n: g.h[n[1]].pos) if orient == "V" else (lambda n: g.v[n[0]].pos)
        base = pos(run[0].a)
        for s in run:
            s.x0, s.x1 = pos(s.a) - base, pos(s.b) - base
    lines.sort(key=lambda l: (l[0], -l[1] if l[0] == "H" else l[1]))
    return lines


def _split(run: list) -> list:
    parts, cur, start = [], [], 0.0
    for s in run:
        if cur and s.x1 - start > MAX_ELEV_M * 1000:
            parts.append(cur)
            cur, start = [], s.x0
        cur.append(s)
    if cur:
        parts.append(cur)
    return parts


def _support_width(cols: dict, g, node: tuple, orient: str, crossing_width: float) -> float:
    """Width of the support at a node along the beam: the column's side, else the crossing beam's width."""
    col = cols.get(g.ref(*node))
    if col:
        b, h = col["section"]
        return float(h if orient == "V" else b)
    return crossing_width


def _run_name(part) -> str:
    return f"{part[0].beam['id']}–{part[-1].beam['id']}" if len(part) > 1 else part[0].beam["id"]


def _signature(part, cols, g, orient, mat) -> tuple:
    """What the elevation of a run depends on, the same whichever end it is read from."""
    b_w = max(s.beam["section"][0] for s in part)
    link = max(((s.beam.get("links") or {}).get("dia") or LINK_DIA) for s in part)
    nodes = [part[0].a] + [s.b for s in part]
    widths = [_support_width(cols, g, n, orient, b_w) for n in nodes]

    def one_way(spans, reqs, widths):
        out = []
        for i in range(len(widths)):
            left = reqs[i - 1][1] if i > 0 else 0
            right = reqs[i][0] if i < len(spans) else 0
            pick = beam_bars(max(left, right, 2 * area(16)), b_w, mat, link)
            out.append((round(widths[i]), pick[:2] if pick else None))
        for s in spans:
            bot = s.beam.get("bottom") or {}
            lk = s.beam.get("links") or {}
            out.append((round(s.x1 - s.x0), tuple(s.beam["section"]), bot.get("n"), bot.get("dia"), lk.get("dia"),
                        lk.get("spacing"), round(s.beam.get("d") or 0)))
        return tuple(out)
    fwd = one_way(part, [(s.req_a, s.req_b) for s in part], widths)
    rev = one_way(part[::-1], [(s.req_b, s.req_a) for s in part[::-1]], widths[::-1])
    return min(fwd, rev, key=repr)


def detail_beams(project, results: dict, basis, out_dir, number: str = "S-201") -> dict:
    """The beam drawing in the office's house style (oracle.studio.detailing.style, from its beam sample): the sheet
    title, then for each floor its title, a row of the beams' cross-sections, an elevation of every beam (identical
    beams drawn once, "2 NO. THUS"), and the floor's BEAM ELEVATIONS QUANTITY TAKE OFF."""
    mat = basis.materials()
    dwg = Drawing("Beam reinforcement detail", project.sheet.source.stem, number, info=getattr(project, "info", None),
                  scale=50, scale_text="1:50 (SECTIONS 1:25) AT A1", notes=general_notes(basis, [
                      "Beams: top bars over the supports extend 0.25 x clear span beyond the support face; the top corner "
                      "bars between them are lapped onto them; bottom bars overlap at interior supports and are turned up "
                      "at end supports.",
                      "Links: closed links (shape 51) at the design spacing over 0.25 x clear span from each support face, "
                      "nominal spacing between. First link 50 mm from the support face. Only the first and last link of each "
                      "zone is drawn; the label gives number x sets, size, mark and spacing.",
                      "Bar marks run in order along the elevations, floor by floor.",
                      "Beam elevations at 1:50, sections at 1:25.",
                  ]))
    g = project.grid
    notes: list = []
    analysis = project.analysis()
    total_bars, mass = 0, {}
    _group_title(dwg, "BEAM REINFORCEMENT DETAIL", 20.0, colour=3)
    dwg.break_row()
    csv_reg = Register()
    for k, lvr in enumerate(results["levels"]):
        cols = {c["ref"]: c for c in analysis[k]["columns"]}
        prefix = _level_prefix(project.levels[k].ga.name)
        # identical runs (the same spans, sections, supports, bars and links, either way round) are drawn once
        groups: dict = {}
        order = []
        for orient, axis, run in beam_lines(project, lvr):
            label = (g.v[axis].label if orient == "V" else g.h[axis].label)
            parts = _split(run)
            key = tuple(_signature(pt, cols, g, orient, mat) for pt in parts)
            if key not in groups:
                order.append(key)
            groups.setdefault(key, []).append((orient, label, parts))
        if not order:
            continue
        reg = Register()
        _group_title(dwg, f"{project.levels[k].ga.name.upper()} BEAMS", BEAM_SIZE["group_title"], colour=3)
        dwg.break_row()
        # compute every elevation first (bars and their positions), give the marks in drawing order, then draw:
        # the sections of the floor in a row above its elevations
        sec_seen: dict = {}
        sections: list = []
        plans = []
        for n_beam, key in enumerate(order, start=1):
            members = groups[key]
            orient, label, parts = members[0]
            for n_part, part in enumerate(parts):
                plan = _plan_elevation(project, cols, orient, label, part, mat, basis, notes, len(members))
                plan["title"] = (f"{prefix} BEAM {n_beam:02d} ({_sizes(part)})" + (" Cont'd" if n_part else ""),
                                 f"{len(members)} NO. THUS" if len(members) > 1 else "")
                plans.append(plan)
        for plan in plans:
            # along the beam from the left, top bars before bottom bars; links (one mark per size) after
            for bar in sorted(plan["bars"], key=lambda q: (q["face"] == "L", round(q["xa"] / 100), q["face"] != "T")):
                n = bar["n"] * plan["times"]
                bar["bar"] = reg.add(bar["member"], bar["dia"], bar["shape"], bar["dims"], 1, n,
                                     kind=bar.get("kind", "Y"), note=bar.get("face", ""))
                csv_reg.add(f"{prefix} {bar['member']}", bar["dia"], bar["shape"], bar["dims"], 1, n,
                            kind=bar.get("kind", "Y"))
            for cut in plan["cuts"]:
                sig = cut["sig"]
                if sig not in sec_seen:
                    n = sum(1 for s_ in sec_seen.values() if s_.startswith(f"({cut['grid']})")) + 1
                    sec_seen[sig] = f"({cut['grid']}) {n}"
                    sections.append((sec_seen[sig], cut))
                cut["name"] = sec_seen[sig]
        for name, cut in sections:
            _section_view(dwg, name, cut, basis)
        dwg.break_row()
        for plan in plans:
            _draw_elevation(dwg, plan)
        dwg.break_row()
        beam_quantity_table(dwg, reg, f"BEAM ELEVATIONS QUANTITY TAKE OFF - {project.levels[k].ga.name.upper()}")
        dwg.break_row()
        total_bars += len(reg.bars)
        for d, kg in reg.total_mass().items():
            mass[d] = round(mass.get(d, 0.0) + kg, 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Beam details.dxf"
    dwg.finish(path)
    csv = write_csv(csv_reg, out_dir / f"{number} Beam bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": total_bars, "mass": mass, "notes": notes}


def _level_prefix(name: str) -> str:
    """"First floor" -> "F.F", "Roof" -> "R.", as the office names its beams."""
    words = name.split()
    if not words:
        return ""
    if words[0].lower().startswith("roof"):
        return "R."
    return ".".join(w[0].upper() for w in words[:2])


def _sizes(part) -> str:
    """"225x450", or "225x450/600" where the depth changes along the run."""
    b = max(s.beam["section"][0] for s in part)
    hs = []
    for s in part:
        if s.beam["section"][1] not in hs:
            hs.append(s.beam["section"][1])
    return f"{b}x{'/'.join(str(h) for h in hs)}"


def _group_title(dwg, text: str, h_mm: float, colour: int = 3) -> None:
    s = dwg.scale
    w = len(text) * h_mm * 0.86 * s
    v = dwg.place(w, h_mm * 1.8 * s, dwg.scale)
    v.text(text, 0, h_mm * 0.3 * s, h_mm, TextEntityAlignment.BOTTOM_LEFT, "G-ANNO-TEXT", style="Arial_B", colour=colour)


# --- one elevation: its bars, links and cuts, before any drawing -----------------------------------------------------

def _plan_elevation(project, cols, orient, label, part, mat, basis, notes, times) -> dict:
    """Everything an elevation shows, in local mm along the beam: supports, bars (with what goes in the schedule),
    link zones and the sections cut through it. Nothing is registered or drawn here."""
    g = project.grid
    c = basis.cover_beam
    fcu = basis.fcu
    b_w = max(s.beam["section"][0] for s in part)
    h_max = max(s.beam["section"][1] for s in part)
    link = max(((s.beam.get("links") or {}).get("dia") or LINK_DIA) for s in part)
    name_run = f"{part[0].beam['id']}–{part[-1].beam['id']}" if len(part) > 1 else part[0].beam["id"]
    member = f"{name_run} (grid {label})"
    nodes = [part[0].a] + [s.b for s in part]
    x_off = part[0].x0
    xs = [part[0].x0 - x_off] + [s.x1 - x_off for s in part]
    widths = [_support_width(cols, g, n, orient, b_w) for n in nodes]
    node_label = [(g.v[n[0]].label if orient == "H" else g.h[n[1]].label) for n in nodes]
    has_col = [g.ref(*n) in cols for n in nodes]
    leg_top = h_max - 2 * c - 2 * link
    bars = []
    # 1. top bars over each support: the design's steel there (Y16-Y25, +100 mm²), 0.25 x clear span past each face
    sup = {}
    for i, x in enumerate(xs):
        left = part[i - 1] if i > 0 else None
        right = part[i] if i < len(part) else None
        req = max(left.req_b if left else 0, right.req_a if right else 0, 2 * area(16))
        pick = beam_bars(req, b_w, mat, link)
        if pick is None:
            notes.append(f"{member}: the top steel at grid {node_label[i]} ({req:.0f} mm²) does not fit in one layer; "
                         "the engineer must arrange it (a wider beam, or a second layer).")
            pick = (2, 25, 2 * area(25))
        n_s, dia = pick[0], pick[1]
        clear_l = xs[i] - xs[i - 1] - (widths[i - 1] + widths[i]) / 2 if left else 0.0
        clear_r = xs[i + 1] - xs[i] - (widths[i] + widths[i + 1]) / 2 if right else 0.0
        xa = x - widths[i] / 2 - up25(0.25 * clear_l) if left else x - widths[i] / 2 + c
        xb = x + widths[i] / 2 + up25(0.25 * clear_r) if right else x + widths[i] / 2 - c
        if left and right:
            shape, dims, legs = "00", {"A": xb - xa}, ()
        else:
            shape, dims, legs = "11", {"A": xb - xa, "B": leg_top}, (("a" if not left else "b", -leg_top),)
        sup[i] = {"xa": xa, "xb": xb, "n": n_s, "dia": dia}
        bars.append({"face": "T", "member": member, "dia": dia, "n": n_s, "shape": shape, "dims": dims, "xa": xa, "xb": xb,
                     "legs": legs, "at": xs[i], "row": 0, "support": i, "left_len": (x - widths[i] / 2 - xa) if left else 0,
                     "right_len": (xb - x - widths[i] / 2) if right else 0, "x_face": (x - widths[i] / 2, x + widths[i] / 2)})
        sup[i]["bar"] = bars[-1]
    # 2. top corner bars through each span, lapped onto the support bars
    hanger = {}
    for i, s in enumerate(part):
        hdia = 16
        lp = lap(hdia, fcu, compression=True)
        xa, xb = sup[i]["xb"] - lp, sup[i + 1]["xa"] + lp
        if xb - xa <= 2 * lp:
            hanger[i] = None
            continue
        bars.append({"face": "T", "member": s.beam["id"], "dia": hdia, "n": 2, "shape": "00", "dims": {"A": xb - xa},
                     "xa": xa, "xb": xb, "legs": (), "at": (xs[i] + xs[i + 1]) / 2, "row": 1})
        hanger[i] = bars[-1]
    # 3. bottom bars, span by span; turned up at the end supports
    bottom = {}
    for i, s in enumerate(part):
        bot = s.beam.get("bottom") or {}
        n_b, dia = int(bot.get("n", 2)), int(bot.get("dia", 16))
        h = s.beam["section"][1]
        ext = up25(max(12 * dia, lap(dia, fcu) / 2))
        first, last = i == 0, i == len(part) - 1
        xa = xs[i] - widths[i] / 2 + c if first else xs[i] - ext
        xb = xs[i + 1] + widths[i + 1] / 2 - c if last else xs[i + 1] + ext
        leg = min(12 * dia, h - 2 * c - 2 * link)
        legs = tuple(x for x in (("a", leg) if first else None, ("b", leg) if last else None) if x)
        if first and last:
            shape, dims = "21", {"A": leg, "B": xb - xa, "C": leg}
        elif first or last:
            shape, dims = "11", {"A": xb - xa, "B": leg}
        else:
            shape, dims = "00", {"A": xb - xa}
        bars.append({"face": "B", "member": s.beam["id"], "dia": dia, "n": n_b, "shape": shape, "dims": dims, "xa": xa,
                     "xb": xb, "legs": legs, "at": (xs[i] + xs[i + 1]) / 2, "row": i % 2, "h": h})
        bottom[i] = bars[-1]
    # 4. links, span by span: the design spacing near the supports, nominal between; one mark per link size
    zones, cuts = [], []
    for i, s in enumerate(part):
        lk = s.beam.get("links") or {"dia": LINK_DIA, "spacing": 200}
        dia, s1 = int(lk["dia"]), float(lk["spacing"])
        b, h = s.beam["section"]
        d = s.beam.get("d") or (h - c - dia - 10)
        asv = 2 * math.pi * dia ** 2 / 4
        s2 = math.floor(max(s1, min(0.75 * d, 300.0, asv * 0.87 * basis.fyv / (0.4 * b))) / 25) * 25
        face_a, face_b = xs[i] + widths[i] / 2, xs[i + 1] - widths[i + 1] / 2
        clear = max(face_b - face_a, 100.0)
        z = min(up25(0.25 * clear), clear / 2)
        if clear < 2500:
            z, s2 = clear / 2, s1
        pos = _link_positions(face_a, face_b, z, s1, s2)
        link_bar = {"face": "L", "member": f"links {b}x{h}", "dia": dia, "n": len(pos), "shape": "51",
                    "dims": {"A": b - 2 * c, "B": h - 2 * c}, "kind": "R", "xa": face_a, "xb": face_b, "legs": (),
                    "at": (face_a + face_b) / 2, "row": 0}
        bars.append(link_bar)
        ranges = ((face_a, face_a + z, s1), (face_a + z, face_b - z, s2), (face_b - z, face_b, s1))
        if clear < 2500:
            ranges = ((face_a, face_b, s1),)
        for za, zb, sp in ranges:
            ps = [q for q in pos if za - 1 <= q <= zb + 1]
            if ps:
                zones.append({"first": ps[0], "last": ps[-1], "n": len(ps), "s": int(sp), "bar": link_bar, "h": h,
                              "top": 0.0})
        # the cuts: near the first support and at midspan
        hg = hanger.get(i)
        bot = bottom[i]
        for kind, x_cut, top_bars in (("S", face_a + 400, (sup[i]["n"], sup[i]["dia"], sup[i]["bar"])),
                                      ("M", (face_a + face_b) / 2, (2, 16, hg) if hg else (sup[i]["n"], sup[i]["dia"],
                                                                                           sup[i]["bar"]))):
            sig = (b, h, top_bars[0], top_bars[1], bot["n"], bot["dia"], dia, int(s1 if kind == "S" else s2))
            cuts.append({"x": x_cut, "sig": sig, "grid": label, "b": b, "h": h, "top": top_bars, "bottom": bot,
                         "link": link_bar, "link_s": int(s1 if kind == "S" else s2), "cover": c, "n_links": len(pos)})
    return {"xs": xs, "widths": widths, "node_label": node_label, "has_col": has_col, "part": part, "h_max": h_max,
            "b_w": b_w, "bars": bars, "zones": zones, "cuts": cuts, "times": times, "cover": c, "link": link}


# --- drawing an elevation -------------------------------------------------------------------------------------------------

def _arrow(v, tip, towards, size):
    """A solid arrowhead at `tip`, pointing away from `towards` (local points)."""
    dx, dy = tip[0] - towards[0], tip[1] - towards[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    base = (tip[0] - ux * size, tip[1] - uy * size)
    w = size * 0.35
    pts = [tip, (base[0] - uy * w, base[1] + ux * w), (base[0] + uy * w, base[1] - ux * w)]
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "Leader Line"})
    h.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)


def _rounded(v, pts, r, layer, colour=None):
    """A bar as a polyline with its bends rounded (radius r, local mm)."""
    if len(pts) < 3:
        out = [(p[0], p[1], 0.0) for p in pts]
    else:
        out = [(pts[0][0], pts[0][1], 0.0)]
        for a, b, c in zip(pts, pts[1:], pts[2:]):
            l1 = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
            l2 = math.hypot(c[0] - b[0], c[1] - b[1]) or 1.0
            rr = min(r, l1 / 2, l2 / 2)
            p1 = (b[0] - (b[0] - a[0]) / l1 * rr, b[1] - (b[1] - a[1]) / l1 * rr)
            p2 = (b[0] + (c[0] - b[0]) / l2 * rr, b[1] + (c[1] - b[1]) / l2 * rr)
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            out.append((p1[0], p1[1], 0.4142 if cross > 0 else -0.4142))
            out.append((p2[0], p2[1], 0.0))
        out.append((pts[-1][0], pts[-1][1], 0.0))
    attribs = {"layer": layer}
    if colour is not None:
        attribs["color"] = colour
    v.d.msp.add_lwpolyline([(*v.p(x, y), 0, 0, bl) for x, y, bl in out], format="xyseb", dxfattribs=attribs)


def _label(v, text, at, shelf_y, shelf_x, layer, h, colour=6, left=True):
    """A bar label on a shelf, its leader ending in a solid arrow at the bar (local points)."""
    tw = len(text) * h * 0.55 * v.scale
    x0 = shelf_x - tw if left else shelf_x
    x1 = shelf_x if left else shelf_x + tw
    v.line((x0, shelf_y), (x1, shelf_y), "Leader Line")
    corner = (shelf_x, shelf_y)
    v.line(corner, at, "Leader Line")
    _arrow(v, at, corner, BEAM_SIZE["arrow"] * v.scale)
    v.text(text, (x0 + x1) / 2, shelf_y + 0.4 * v.scale, h, TextEntityAlignment.BOTTOM_CENTER, layer,
           style="Rebar Label ARIALN", colour=colour)


def _flag(v, x, y, name, up):
    """The office's section mark: "(A) 1" in red, with an open triangle and a stop line."""
    k = v.scale
    v.text(name, x - 0.8 * k, y, BEAM_SIZE["section_label"], TextEntityAlignment.MIDDLE_RIGHT, "Section Label",
           style="Rebar Label ARIALN", colour=1)
    t = 1.2 * k
    v.pline([(x + t, y + t * 0.8), (x, y), (x + t, y - t * 0.8), (x + t, y + t * 0.8)], "Section Line", closed=False)
    v.line((x + t * 1.5, y + t), (x + t * 1.5, y - t), "Section Line")


def _break(v, x, y, w):
    """A break line across a column stub."""
    k = v.scale
    v.pline([(x - w / 2 - 0.6 * k, y), (x - 0.4 * k, y), (x - 0.15 * k, y + 0.6 * k), (x + 0.15 * k, y - 0.6 * k),
             (x + 0.4 * k, y), (x + w / 2 + 0.6 * k, y)], "Break Line")


def _draw_elevation(dwg, plan) -> None:
    xs, widths, h_max = plan["xs"], plan["widths"], plan["h_max"]
    part, c, link = plan["part"], plan["cover"], plan["link"]
    k = 50                                             # local mm per printed mm at 1:50
    L = xs[-1]
    margin = 1500.0
    H = h_max + 3000.0
    top = H - 1650.0
    v = dwg.place(L + 2 * margin, H + 12 * k, 50, gap=14.0)
    v.oy += 12 * k * v.f
    X = lambda x: x + margin                            # noqa: E731
    stub = 700.0
    # concrete: beam outline span by span, column stubs with break lines
    for i, s in enumerate(part):
        h = s.beam["section"][1]
        v.line((X(xs[i] + widths[i] / 2), top), (X(xs[i + 1] - widths[i + 1] / 2), top), "Front Elevation Line")
        v.line((X(xs[i] + widths[i] / 2), top - h), (X(xs[i + 1] - widths[i + 1] / 2), top - h), "Front Elevation Line")
    for i, x in enumerate(xs):
        w = widths[i]
        h_here = max(s.beam["section"][1] for s in part if (xs[i] in (xs[part.index(s)], xs[part.index(s) + 1])))
        for xe in (x - w / 2, x + w / 2):
            v.line((X(xe), top + stub), (X(xe), top - h_here - (stub if plan["has_col"][i] else 0)), "Front Elevation Line")
        _break(v, X(x), top + stub, w)
        if plan["has_col"][i]:
            _break(v, X(x), top - h_here - stub, w)
        # grid: line, bubble, label
        v.line((X(x), top - h_here - stub - 300), (X(x), top + 1300), "Axis Line(Dir 2)")
        r = BEAM_SIZE["grid_bubble_r"] * k
        v.circle((X(x), top + 1300 + r), r, "Axis Circle(Dir 2)", fill=False)
        v.text(plan["node_label"][i], X(x), top + 1300 + r, BEAM_SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER,
               "Axis Label(Dir 1)", style="Axis Label(Dir 1)", colour=7)
    for i in range(len(xs) - 1):
        v.dim((X(xs[i]), top + 1100), (X(xs[i + 1]), top + 1100), 0, house="beam", layer="Dimension Line")
    # bars
    y_top_bar = top - c - link
    for bar in plan["bars"]:
        if bar["face"] == "L":
            continue
        dia = bar["dia"]
        if bar["face"] == "T":
            y = y_top_bar - dia / 2 - (30 if bar["row"] == 1 else 0)
        else:
            y = top - bar["h"] + c + link + dia / 2 + (dia if bar["row"] else 0)
        pts = [(X(bar["xa"]), y), (X(bar["xb"]), y)]
        for end, leg in bar["legs"]:
            q = pts[0] if end == "a" else pts[-1]
            e = (q[0], q[1] + leg)
            if end == "a":
                pts.insert(0, e)
            else:
                pts.append(e)
        _rounded(v, pts, 2.5 * dia, "Rebar Line", colour=1)
        bar["y"] = y
    # link zones: the first and last link drawn, the label between with arrows to them
    for z in plan["zones"]:
        yb, yt = top - z["h"] + c, top - c
        for xq in (z["first"], z["last"]):
            v.line((X(xq), yb), (X(xq), yt), "Link Line")
        ym = top - z["h"] / 2
        text = f"{z['n']}x1{('R' if z['bar'].get('kind') == 'R' else 'Y')}{z['bar']['dia']}-{int(z['bar']['bar'].mark)}-{z['s']}"
        tw = len(text) * BEAM_SIZE["label"] * 0.55 * k
        xm = (z["first"] + z["last"]) / 2
        if z["last"] - z["first"] > tw + 6 * k:
            v.text(text, X(xm), ym, BEAM_SIZE["label"], TextEntityAlignment.MIDDLE_CENTER, "Link Label", style="Rebar Label ARIALN",
                   colour=3)
            for end, far in ((X(xm - tw / 2 - 1 * k), X(z["first"])), (X(xm + tw / 2 + 1 * k), X(z["last"]))):
                v.line((end, ym), (far, ym), "Leader Line")
                _arrow(v, (far, ym), (end, ym), BEAM_SIZE["arrow"] * k)
        else:                                          # a short zone: the label below the beam on a leader
            _label(v, text, (X(xm), ym), top - z["h"] - 1300, X(xm), "Link Label", BEAM_SIZE["label"], colour=3)
    # bar labels: top bars above the beam, bottom bars below, staggered so none overlap
    used = {"T": [], "B": []}
    for bar in plan["bars"]:
        if bar["face"] not in ("T", "B"):
            continue
        text = f"{bar['n']}Y{bar['dia']}-{int(bar['bar'].mark)}"
        span = bar["xb"] - bar["xa"]
        at_x = bar["xa"] + span * (0.3 if bar["face"] == "T" else 0.35)
        row = 0
        while any(abs(at_x - u) < 25 * k and r_ == row for u, r_ in used[bar["face"]]):
            row += 1
            if row > 2:
                at_x += 10 * k
                row = 0
        used[bar["face"]].append((at_x, row))
        if bar["face"] == "T":
            shelf_y = top + 350 + row * 250
        else:
            shelf_y = top - bar["h"] - 450 - row * 250
        _label(v, text, (X(at_x), bar["y"]), shelf_y, X(at_x), "Top Rebar Label" if bar["face"] == "T" else "Rebar Label",
               BEAM_SIZE["label"])
    # curtailment of the top bars over the supports, dimensioned under the beam
    for bar in plan["bars"]:
        if bar.get("support") is None:
            continue
        fa, fb = bar["x_face"]
        y_d = top - h_max - 250
        if bar["left_len"]:
            v.dim((X(bar["xa"]), y_d), (X(fa), y_d), 0, house="beam", layer="Dimension Line")
        if bar["right_len"]:
            v.dim((X(fb), y_d), (X(bar["xb"]), y_d), 0, house="beam", layer="Dimension Line")
    # section marks above and below the beam at each cut
    for cut in plan["cuts"]:
        _flag(v, X(cut["x"]), top + 750, cut["name"], True)
        _flag(v, X(cut["x"]), top - cut["h"] - 950, cut["name"], False)
    title, thus = plan["title"]
    W = L + 2 * margin
    v.text(title, W / 2, -2.5 * k, BEAM_SIZE["beam_name"], TextEntityAlignment.MIDDLE_CENTER, "beam name", style="Beam Label", colour=7)
    if thus:
        v.text(thus, W / 2, -8.0 * k, BEAM_SIZE["beam_name"], TextEntityAlignment.MIDDLE_CENTER, "beam name", style="Beam Label",
               colour=7)


def _link_positions(a: float, b: float, z: float, s1: float, s2: float) -> list:
    out = []
    x = a + 50
    while x <= a + z:
        out.append(x)
        x += s1
    x = out[-1] + s2 if out else a + z
    while x < b - z:
        out.append(x)
        x += s2
    x = b - 50
    tail = []
    while x >= b - z:
        tail.append(x)
        x -= s1
    return out + sorted(tail)


# --- a cross-section -------------------------------------------------------------------------------------------------------

def _section_view(dwg, name: str, cut: dict, basis) -> None:
    """The office's section: concrete (yellow), the link (red, rounded, with its hook), the bars as circles, b and h
    dimensioned, the link and bar labels on leaders, titled "(A) 1 - 1"."""
    b, h, c = cut["b"], cut["h"], cut["cover"]
    k = 25
    W = b + 1500
    v = dwg.place(W, h + 1050, 25, gap=8.0)
    ox, oy = 330.0, 520.0
    v.rect(ox, oy, ox + b, oy + h, "Beam Line(D)")
    ld = cut["link"]["dia"]
    ib = c + ld / 2
    _rounded(v, [(ox + ib, oy + h - ib), (ox + ib, oy + ib), (ox + b - ib, oy + ib), (ox + b - ib, oy + h - ib),
                 (ox + ib, oy + h - ib)], 2 * ld, "Rebar Line", colour=1)
    hx, hy = ox + b - ib, oy + h - ib
    for off in (0, 1.2 * ld):                           # the 135° hook at the top corner
        v.line((hx - 2.5 * ld - off, hy - off), (hx - 5 * ld - off, hy - 2.5 * ld - off), "Rebar Line")
    n_t, d_t, bar_t = cut["top"]
    n_b, d_b = cut["bottom"]["n"], cut["bottom"]["dia"]

    def row(n, dia, y):
        x0, x1 = ox + c + ld + dia / 2, ox + b - c - ld - dia / 2
        for i in range(n):
            x = x0 + (x1 - x0) * (i / (n - 1) if n > 1 else 0.5)
            v.circle((x, y), dia / 2, "Rebar Line", fill=False)
        return (x1, y)
    t_at = row(n_t, d_t, oy + h - c - ld - d_t / 2)
    b_at = row(n_b, d_b, oy + c + ld + d_b / 2)
    v.dim((ox, oy), (ox + b, oy), -110, house="beam", layer="Dimension Line")
    v.dim((ox, oy), (ox, oy + h), -110, vertical=True, house="beam", layer="Dimension Line")
    t_mark = int(bar_t["bar"].mark) if bar_t else ""
    _label(v, f"{n_t}Y{d_t}-{t_mark}", t_at, oy + h + 170, ox + b + 90, "Top Rebar Label", BEAM_SIZE["label"], left=False)
    _label(v, f"{cut['n_links']}{'R' if cut['link'].get('kind') == 'R' else 'Y'}{ld}-{int(cut['link']['bar'].mark)}-{cut['link_s']}",
           (ox + b - ib, oy + h * 0.55), oy + h * 0.75, ox + b + 160, "Link Label", BEAM_SIZE["label"], colour=3, left=False)
    _label(v, f"{n_b}Y{d_b}-{int(cut['bottom']['bar'].mark)}", b_at, oy - 150, ox + b + 90, "Rebar Label", BEAM_SIZE["label"],
           left=False)
    v.text(f"{name} - {name.split()[-1]}", ox + b / 2, oy - 260, BEAM_SIZE["section_label"] * 1.4, TextEntityAlignment.TOP_CENTER,
           "Section Label", style="Rebar Label ARIALN", colour=1)


# --- the office's beam schedule ------------------------------------------------------------------------------------------

def beam_quantity_table(dwg, reg, title: str) -> None:
    """BEAM ELEVATIONS QUANTITY TAKE OFF: a summary by size (unit weight, length, weight, total weight), then NO,
    SIZE, QUA, LENGTH (mm), TOTAL (m) and FORM for every mark. Headers red, values right-aligned, double frame."""
    s = dwg.scale
    cols = (("NO", 14.0), ("SIZE", 14.0), ("QUA", 14.0), ("LENGTH (mm)", 30.0), ("TOTAL", 27.0), ("FORM", 38.0))
    W = sum(w for _, w in cols)
    sizes = sorted({b.dia for b in reg.bars})
    lengths = {d: sum(b.total * b.length for b in reg.bars if b.dia == d) / 1000.0 for d in sizes}
    weights = {d: lengths[d] * UNIT_WEIGHT.get(d, 0.00617 * d * d) for d in sizes}
    row_h, row_shape = 7.0, 13.0
    x0_, y0_, x1_, y1_ = dwg._area
    room = (y1_ - y0_) / s - 10
    head = 10.0 + 7.0 * (len(sizes) + 2) + 3.0 + 7.0
    chunks, cur, used = [], [], head
    for b in reg.bars:
        hh = row_shape if b.shape in ("51", "21") else row_h
        if cur and used + hh > room:
            chunks.append(cur)
            cur, used = [], 7.0 + 10.0
        cur.append(b)
        used += hh
    chunks.append(cur)
    red, txt = 1, 7
    for n, chunk in enumerate(chunks):
        first = n == 0
        body = sum(row_shape if b.shape in ("51", "21") else row_h for b in chunk)
        top_part = head if first else 10.0 + 7.0
        Ht = top_part + body
        v = dwg.place(W * s + 2 * s, Ht * s + 2 * s, dwg.scale)
        v.rect(0, 0, W * s + 2 * s, Ht * s + 2 * s, "Quantity Table Line")
        ox, oy = 1 * s, 1 * s
        T = lambda y: oy + (Ht - y) * s                 # noqa: E731
        v.rect(ox, oy, ox + W * s, oy + Ht * s, "Quantity Table Line")
        v.text(title + (" (CONTINUED)" if n else ""), ox + W * s / 2, T(5.0), 3.0, TextEntityAlignment.MIDDLE_CENTER,
               "Quantity Table Title", style="Quantity Table Title", colour=red)
        y = 10.0
        v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
        if first:
            sc = ((14.0, "SIZE"), (W - 14 - 27 - 30, "UNIT WEIGHT (Kg/m)"), (30.0, "LENGTH (m)"), (27.0, "T.WEIGHT (Kg)"))
            xs_ = [0.0]
            for w, _ in sc:
                xs_.append(xs_[-1] + w)
            for (w, name), xa in zip(sc, xs_):
                v.text(name, ox + (xa + w / 2) * s, T(y + 3.5), 2.2, TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Header",
                       style="Quantity Table Header", colour=red)
            y += 7.0
            v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
            for d in sizes:
                vals = (f"Y{d}", f"{UNIT_WEIGHT.get(d, 0.00617 * d * d):.3f}", f"{lengths[d]:,.1f}", f"{weights[d]:,.1f}")
                for (w, _), xa, val in zip(sc, xs_, vals):
                    v.text(val, ox + (xa + w - 1.5) * s, T(y + 3.5), 2.2, TextEntityAlignment.MIDDLE_RIGHT, "Quantity Table Text",
                           style="Quantity Table Text", colour=txt)
                y += 7.0
                v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
            v.text("T.WEIGHT (Kg)", ox + (xs_[3] - 1.5) * s, T(y + 3.5), 2.2, TextEntityAlignment.MIDDLE_RIGHT,
                   "Quantity Table Header", style="Quantity Table Header", colour=red)
            v.text(f"{sum(weights.values()):,.1f}", ox + (W - 1.5) * s, T(y + 3.5), 2.2, TextEntityAlignment.MIDDLE_RIGHT,
                   "Quantity Table Header", style="Quantity Table Header", colour=red)
            for xa in xs_[1:-1]:
                v.line((ox + xa * s, T(10.0)), (ox + xa * s, T(y if xa != xs_[3] else y + 7.0)), "Quantity Table Line")
            y += 7.0
            v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
            y += 3.0
            v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
        x = 0.0
        for name, w in cols:
            v.text(name, ox + (x + w / 2) * s, T(y + 3.5), 2.2, TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Header",
                   style="Quantity Table Header", colour=red)
            x += w
        y_head = y
        y += 7.0
        v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
        for b in chunk:
            hh = row_shape if b.shape in ("51", "21") else row_h
            vals = (str(int(b.mark)), str(b.dia), str(b.total), str(b.length), f"{b.total * b.length / 1000:.2f}")
            x = 0.0
            for (name, w), val in zip(cols, vals):
                v.text(val, ox + (x + w - 1.5) * s, T(y + hh / 2), 2.2, TextEntityAlignment.MIDDLE_RIGHT, "Quantity Table Text",
                       style="Quantity Table Text", colour=txt)
                x += w
            _beam_form(v, b, ox + (x + 3) * s, ox + (x + cols[-1][1] - 3) * s, T(y + hh / 2), s)
            y += hh
            v.line((ox, T(y)), (ox + W * s, T(y)), "Quantity Table Line")
        x = 0.0
        for _, w in cols[:-1]:
            x += w
            v.line((ox + x * s, T(y_head)), (ox + x * s, T(y)), "Quantity Table Line")


def _beam_form(v, b, xa, xb, ym, s) -> None:
    """The bar's shape in the FORM column, with its lengths: straight, bent at one or both ends, or a closed link."""
    lay = "Quantity Table Rebar Line"
    small = 1.6
    A, B, C = b.dims.get("A", 0), b.dims.get("B", 0), b.dims.get("C", 0)
    leg = 1.8 * s

    def t(val, x, y, al):
        v.text(str(val), x, y, small, al, lay, style="Quantity Table Text")
    if b.shape == "51":                                 # a closed link, 135° hooks
        w, h = 7 * s, 9 * s
        cx = (xa + xb) / 2
        pts = [(cx - w / 2, ym + h / 2), (cx - w / 2, ym - h / 2), (cx + w / 2, ym - h / 2), (cx + w / 2, ym + h / 2),
               (cx - w / 2, ym + h / 2)]
        v.d.msp.add_lwpolyline([v.p(*q) for q in pts], dxfattribs={"layer": lay, "color": 7})
        v.line((cx + w / 2, ym + h / 2 - 1.5 * s), (cx + w / 2 - 2 * s, ym + h / 2 - 3.5 * s), lay)
        t(A, cx, ym - h / 2 - 0.5 * s, TextEntityAlignment.TOP_CENTER)
        t(A, cx, ym + h / 2 + 0.5 * s, TextEntityAlignment.BOTTOM_CENTER)
        t(B, cx - w / 2 - 0.6 * s, ym, TextEntityAlignment.MIDDLE_RIGHT)
        t(B, cx + w / 2 + 0.6 * s, ym, TextEntityAlignment.MIDDLE_LEFT)
        return
    y = ym - leg / 3
    if b.shape == "21":
        pts = [(xa, y + leg), (xa, y), (xb, y), (xb, y + leg)]
        t(A, xa - 0.5 * s, y + leg / 2, TextEntityAlignment.MIDDLE_RIGHT)
        t(C, xb + 0.5 * s, y + leg / 2, TextEntityAlignment.MIDDLE_LEFT)
        main = B
    elif b.shape == "11":
        pts = [(xa, y + leg), (xa, y), (xb, y)]
        t(B, xa - 0.5 * s, y + leg / 2, TextEntityAlignment.MIDDLE_RIGHT)
        main = A
    else:
        pts = [(xa, y), (xb, y)]
        main = A or b.length
    v.d.msp.add_lwpolyline([v.p(*q) for q in pts], dxfattribs={"layer": lay, "color": 7})
    t(main, (xa + xb) / 2, y + 0.6 * s, TextEntityAlignment.BOTTOM_CENTER)
