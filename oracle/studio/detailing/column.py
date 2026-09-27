"""Oracle Studio — Column Details

Purpose:
    The column detail drawing: every column position followed up through the building (a stack), identical
    stacks grouped into column types, and for each type an elevation from the top of the footing to the top
    of the stack (floor levels, beams, kickers, main bars with their laps, link zones) and a cross-section of
    each storey; with the bar bending schedule. The rules are those of the column-detailing skill
    (oracle/studio/skills/column-detailing/SKILL.md).

Role in Oracle:
    One of Studio's five detail drawings. Reads the BS 8110 column design, and the footing depths from the
    foundation design.

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs, foundation.

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

from ezdxf.enums import TextEntityAlignment

from .bbs import draw_schedule, write_csv
from .foundation import KICKER
from .rules import Register, lap, up25
from .sheet import Drawing, general_notes


def column_stacks(project, results: dict) -> list:
    """[(refs as one list later), storeys]: each stack is a list of (level index, designed column) going up."""
    levels = results.get("levels", [])
    by_ref: dict = {}
    for k, lv in enumerate(levels):
        for c in lv["columns"]:
            by_ref.setdefault(c["ref"], {})[k] = c
    stacks = []
    for ref, per in by_ref.items():
        ks = sorted(per)
        run = []
        for k in ks:
            if run and k != run[-1][0] + 1:
                stacks.append((ref, run))
                run = []
            run.append((k, per[k]))
        if run:
            stacks.append((ref, run))
    return stacks


def column_types(project, results: dict) -> dict:
    """{grid ref: type name ("C1", ...)}, numbered as on the column drawing (by section, storey by storey, in
    grid order), so every drawing marks a column with the same type."""
    types: dict = {}
    for ref, run in column_stacks(project, results):
        sig = (run[0][0],) + tuple((k, tuple(c["section"])) for k, c in run)
        types.setdefault(sig, []).append(ref)
    g = project.grid

    def order(refs):
        n = g.parse(refs[0])
        return (-g.h[n[1]].pos, g.v[n[0]].pos) if n else (0, 0)
    out = {}
    for n_type, refs in enumerate(sorted(types.values(), key=order), start=1):
        for r in refs:
            out.setdefault(r, f"C{n_type}")
    return out


def _beam_depth(level_result: dict, ref: str) -> float:
    return max((b["section"][1] for b in level_result["beams"] if ref in (b["from"], b["to"])), default=450)


def _layout(n: int) -> tuple:
    """Bars on the faces along b (top and bottom of the section) and along h (the sides), corners included."""
    if n % 4 == 0:
        p = n // 4 + 1
        return p, p
    return n // 4 + 2, n // 4 + 1


def detail_columns(project, results: dict, basis, out_dir, pads=None, number: str = "S-301") -> dict:
    levels = results.get("levels", [])
    elev = [lv["elevation"] for lv in levels]
    base = -basis.foundation_depth
    footing_h = {p.ref: p.h for p in (pads or [])}
    stacks = column_stacks(project, results)
    # one type per set of sections, storey by storey; each storey of a type gets the heaviest bars and the closest
    # links any of its columns needs
    types: dict = {}
    for ref, run in stacks:
        sig = (run[0][0],) + tuple((k, tuple(c["section"])) for k, c in run)
        types.setdefault(sig, []).append((ref, run))
    governing: dict = {}
    for sig, members in types.items():
        storeys = []
        for n_st in range(len(members[0][1])):
            cols = [run[n_st][1] for _, run in members]
            bars = max((c.get("bars") or {"n": 4, "dia": 16} for c in cols), key=lambda b: (b["n"] * b["dia"] ** 2, b["n"]))
            links = min((c.get("links") or {"dia": 10, "spacing": 175} for c in cols), key=lambda l: (l["spacing"], -l["dia"]))
            k = members[0][1][n_st][0]
            storeys.append((k, {**cols[0], "bars": bars, "links": links}))
        governing[sig] = storeys
    g = project.grid

    def order(refs):
        n = g.parse(refs[0])
        return (-g.h[n[1]].pos, g.v[n[0]].pos) if n else (0, 0)

    dwg = Drawing("Column details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50, notes=general_notes(basis, [
        f"Column bars lap above a {KICKER} mm kicker at every floor; laps to BS 8110 Table 3.27 (compression). The bars of "
        "the storey below are cranked 1 in 10 at the lap.",
        "Links: closed links (shape 51), continued through the beam-column joints; first link 50 mm above the kicker.",
        "Column starters in the footings are scheduled with the footings (drawing S-101).",
        "Column elevations at 1:50, sections at 1:25.",
    ]))
    reg = Register()
    summary = []
    for n_type, (sig, members) in enumerate(sorted(types.items(), key=lambda kv: order([m[0] for m in kv[1]])), start=1):
        name = f"C{n_type}"
        refs = [m[0] for m in members]
        run = governing[sig]
        depth = max((footing_h.get(r, 400) for r in refs), default=400)
        _type_elevation(dwg, name, refs, run, levels, elev, base, depth, reg, basis)
        summary.append({"type": name, "refs": refs, "storeys": len(run)})
    draw_schedule(dwg, reg)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Column details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Column bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(),
            "types": summary, "notes": []}


def _type_elevation(dwg, name, refs, run, levels, elev, base, footing_h, reg, basis) -> None:
    c = basis.cover_column
    fcu = basis.fcu
    k0 = run[0][0]
    on_footing = k0 == 0
    y_bot0 = 0.0
    floors = []                                        # (y of the storey's bottom, y of its top) in local mm
    for k, _col in run:
        bottom = (base if k == 0 else elev[k - 1])
        floors.append(((bottom - (base if on_footing else elev[k0 - 1])) * 1000,
                       (elev[k] - (base if on_footing else elev[k0 - 1])) * 1000))
    total_h = floors[-1][1]
    b_max = max(col["section"][0] for _, col in run)
    W = 5200.0
    Hh = total_h + 2200.0
    v = dwg.place(W, Hh, 50)
    x0 = 2000.0                                        # the column's left face
    y0 = 900.0                                         # the top of the footing (or of the beam it starts on)
    Y = lambda y: y0 + y                               # noqa: E731
    # the footing or the supporting beam at the bottom
    if on_footing:
        fw = 1400.0
        v.rect(x0 + b_max / 2 - fw / 2, Y(-footing_h), x0 + b_max / 2 + fw / 2, Y(0))
        v.hatch_concrete([(x0 + b_max / 2 - fw / 2, Y(-footing_h)), (x0 + b_max / 2 + fw / 2, Y(-footing_h)),
                          (x0 + b_max / 2 + fw / 2, Y(0)), (x0 + b_max / 2 - fw / 2, Y(0))])
        v.text(f"TOP OF FOOTING {base:+.3f}", x0 + b_max / 2 + fw / 2 + 150, Y(-footing_h / 2), 2.2,
               TextEntityAlignment.MIDDLE_LEFT)
    else:
        bd = _beam_depth(levels[k0 - 1], refs[0])
        v.rect(x0 - 700, Y(-bd), x0 + b_max + 700, Y(0))
        v.text(f"STARTS ON BEAM AT {elev[k0 - 1]:+.3f}", x0 + b_max + 800, Y(-bd / 2), 2.2,
               TextEntityAlignment.MIDDLE_LEFT)
    sections = []
    for idx, ((k, col), (yb, yt)) in enumerate(zip(run, floors)):
        b, h = col["section"]
        bars = col.get("bars") or {"n": 4, "dia": 16}
        n, dia = int(bars["n"]), int(bars["dia"])
        lk = col.get("links") or {"dia": 10, "spacing": 175}
        ldia, sp = int(lk["dia"]), int(lk["spacing"])
        bd = _beam_depth(levels[k], refs[0])
        top_storey = idx == len(run) - 1
        # concrete
        v.line((x0, Y(yb)), (x0, Y(yt - bd)))
        v.line((x0 + b, Y(yb)), (x0 + b, Y(yt - bd)))
        v.line((x0, Y(yb + KICKER)), (x0 + b, Y(yb + KICKER)), "S-DETL-CONC-HIDN")
        v.pline([(x0 - 900, Y(yt - bd)), (x0, Y(yt - bd))])
        v.pline([(x0 + b, Y(yt - bd)), (x0 + b + 900, Y(yt - bd))])
        v.line((x0 - 900, Y(yt)), (x0 + b + 900, Y(yt)))
        for xe in (x0 - 900, x0 + b + 900):
            v.pline([(xe, Y(yt - bd - 60)), (xe, Y(yt - bd / 2 - 40)), (xe + 60, Y(yt - bd / 2)), (xe - 60, Y(yt - bd / 2 + 20)),
                     (xe, Y(yt - bd / 2 + 40)), (xe, Y(yt + 60))])
        v.text(f"{elev[k]:+.3f}", x0 + b + 1000, Y(yt), 2.4, TextEntityAlignment.MIDDLE_LEFT)
        # main bars: from the kicker (or the footing) up through the floor to lap above the next kicker
        lp = lap(dia, fcu, compression=True)
        y_start = yb if idx > 0 or on_footing else yb + c
        if top_storey:
            y_end = yt - c
            leg = up25(max(12 * dia, 150))
            bar = reg.add(f"{name} storey {idx + 1}", dia, "11", {"A": y_end - y_start, "B": leg}, len(refs), n)
        else:
            y_end = yt + KICKER + lp
            bar = reg.add(f"{name} storey {idx + 1}", dia, "00", {"A": y_end - y_start}, len(refs), n)
        inset = c + ldia + dia / 2
        for side in (0, 1):
            x = x0 + inset if side == 0 else x0 + b - inset
            crank = 0 if top_storey else (dia if side == 0 else -dia)
            pts = [(x, Y(y_start)), (x, Y(yt - 150))] if not top_storey else [(x, Y(y_start)), (x, Y(y_end))]
            if not top_storey:
                pts += [(x + crank, Y(yt + KICKER - 10)), (x + crank, Y(y_end))]
            else:
                pts += [(x + (leg if side == 0 else -leg), Y(y_end))]
            v.pline(pts, "S-DETL-REIN")
        if not top_storey:
            v.dim((x0 + b, Y(yt + KICKER)), (x0 + b, Y(yt + KICKER + lp)), 700, vertical=True, text=f"LAP {lp}")
        # links
        first = yb + KICKER + 50 if (idx > 0 or on_footing) else yb + 50
        y = first
        count = 0
        while y <= yt - c:
            v.line((x0 + c, Y(y)), (x0 + b - c, Y(y)), "S-DETL-LINK")
            y += sp
            count += 1
        link = reg.add(f"{name} storey {idx + 1}", ldia, "51", {"A": b - 2 * c, "B": h - 2 * c}, len(refs), count, kind="R")
        v.leader((x0 + b - c, Y((yb + yt) / 2 - 200)), (x0 + b + 700, Y((yb + yt) / 2 - 600)), f"{count}R{ldia}-{link.mark}-{sp}")
        v.leader((x0 + inset, Y((yb + yt) / 2 + 300)), (x0 - 700, Y((yb + yt) / 2 + 700)), f"{n}Y{dia}-{bar.mark}")
        v.dim((x0 - 350, Y(yb)), (x0 - 350, Y(yt)), -250, vertical=True)
        letter = f"{name}-{idx + 1}"
        v.line((x0 - 150, Y((yb + yt) / 2 + 150)), (x0 + b + 450, Y((yb + yt) / 2 + 150)), "S-DETL-SECT")
        v.text(f"{letter}", x0 + b + 500, Y((yb + yt) / 2 + 150), 3.0, TextEntityAlignment.MIDDLE_LEFT)
        sections.append({"letter": letter, "b": b, "h": h, "n": n, "dia": dia, "ldia": ldia, "sp": sp, "count": count,
                         "bar": bar.mark, "link": link.mark, "cover": c})
    v.title(f"COLUMN TYPE {name} ({len(refs)} NO.)", "SCALE 1:50", W)
    # every grid position the type applies to, wrapped under the title
    lines, cur = [], "AT "
    for i, r in enumerate(refs):
        piece = r + (", " if i < len(refs) - 1 else "")
        if len(cur) + len(piece) > 64:
            lines.append(cur.rstrip())
            cur = ""
        cur += piece
    lines.append(cur)
    for i, line in enumerate(lines):
        dwg.text(line, (v.ox + W * v.f / 2, v.oy - (18.5 + 3.5 * i) * dwg.scale), 2.2, TextEntityAlignment.MIDDLE_CENTER,
                 "S-DETL-TEXT")
    for sec in sections:
        _section(dwg, sec)


def _section(dwg, sec: dict) -> None:
    b, h, c = sec["b"], sec["h"], sec["cover"]
    W = b + 1500
    v = dwg.place(W, h + 900, 25)
    ox, oy = 350.0, 450.0
    outline = [(ox, oy), (ox + b, oy), (ox + b, oy + h), (ox, oy + h)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    ld, d = sec["ldia"], sec["dia"]
    v.rect(ox + c, oy + c, ox + b - c, oy + h - c, "S-DETL-LINK")
    pb, ph = _layout(sec["n"])
    inner = (ox + c + ld + d / 2, oy + c + ld + d / 2, ox + b - c - ld - d / 2, oy + h - c - ld - d / 2)
    pts = set()
    for k in range(pb):
        x = inner[0] + (inner[2] - inner[0]) * k / max(pb - 1, 1)
        pts.add((round(x, 1), inner[1]))
        pts.add((round(x, 1), inner[3]))
    for k in range(ph):
        y = inner[1] + (inner[3] - inner[1]) * k / max(ph - 1, 1)
        pts.add((inner[0], round(y, 1)))
        pts.add((inner[2], round(y, 1)))
    for p in pts:
        v.circle(p, d / 2)
    v.leader((inner[2], inner[3]), (ox + b + 250, oy + h + 120), f"{sec['n']}Y{d}-{sec['bar']}")
    v.leader((ox + b - c, oy + h / 2), (ox + b + 250, oy + h / 2 - 150), f"R{ld}-{sec['link']}-{sec['sp']}")
    v.dim((ox, oy), (ox + b, oy), -250)
    v.dim((ox, oy), (ox, oy + h), -250, vertical=True)
    v.title(f"SECTION {sec['letter']}", "SCALE 1:25", W)
