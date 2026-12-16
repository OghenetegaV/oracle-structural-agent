"""Oracle Studio — Design Calculation Sheets

Purpose:
    The structural design calculations of a project as a set of A4 calculation sheets for approval, in the form
    checking engineers and approving authorities expect: every sheet headed with the project, job number, part of
    the structure, sheet number and who made and checked it; three columns, the code reference (Ref), the
    calculation, and its result (Output). The set: a cover (with the engineer's name, registration number and a
    box for the seal), the contents, the design basis (codes, materials, covers, assumptions), the loads, the
    analysis (the STAAD.Pro model and its support reactions), then every slab panel, beam, column, footing and
    staircase as designed, the beam and column schedules, and the STAAD.Pro input as an appendix.

Role in Oracle:
    Export of the design (server /api/export/calcs). Nothing is designed here: every figure is the design's own
    (oracle.studio.design results), so the sheets say exactly what the drawings were made from.

Dependencies:
    matplotlib (PDF pages; already used for plotting the drawings), oracle.studio.design, loads, staad.

Consumers:
    oracle.studio.server, tests.

Status:
    Oracle Studio.

Migration/Notes:
    The sheets carry the design's own clause references, taken from each calculation line ("(Table 3.8)",
    "(cl 3.7.7)") into the Ref column; where a line compares a value with its limit ("0.104 ≤ 0.156", "27.1
    against 29.4") the Output column says OK or NOT OK from the numbers. Where the design fails anywhere, or is out
    of date, every sheet is marked NOT FOR APPROVAL: the set is approval-ready only when the design is.
"""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from .calcmath import check, line_to_math

# --- the page (A4 portrait, mm) ---------------------------------------------------------------------------------

PAGE_W, PAGE_H = 210.0, 297.0
LEFT, RIGHT = 14.0, 196.0
X_REF, X_CALC, X_OUT = LEFT, 38.0, 158.0            # column edges: Ref | Calculations | Output
TOP_BODY, BOTTOM_BODY = 50.0, 280.0
FONT = 8.0                                           # pt
LINE = 3.9                                           # mm per line at FONT
PT = 25.4 / 72.0                                     # mm per point
INK, GREY, RED, GREEN = "#111111", "#666666", "#c0221a", "#16794a"


# --- reading a calculation line -----------------------------------------------------------------------------------

_CODE_PREFIX = r"(?:(?:BS\s?\d{4}(?:-\d)?(?::\d{4})?|EN\s?\d{4}(?:-\d-\d)?|ACI\s?318M?(?:-\d{2})?)\s+)?"
_REF = re.compile(_CODE_PREFIX + r"(?:cl(?:ause)?\.?\s*\d+(?:\.\d+)+(?:\(\d+\))?|Table\s*\d+(?:\.\d+)*(?:\s?[A-Z]\d?)?|Chapter\s*\d+"
                  r"|Fig(?:ure)?\.?\s*\d+(?:\.\d+)?|[Ee]xpression\s*\(?\d+\.\d+[a-z]?\)?)")
_PURE_REF = re.compile(r"\s*\((?:\s*" + _CODE_PREFIX + r"(?:cl\.?\s*\d+(?:\.\d+)+(?:\(\d+\))?|Table\s*\d+(?:\.\d+)*(?:\s?[A-Z]\d?)?|Chapter\s*\d+"
                       r"|Fig\.?\s*\d+(?:\.\d+)?|[Ee]xpression\s*\(?\d+\.\d+[a-z]?\)?)\s*[,;]?\s*)+\)")
_NUM = r"(-?\d+(?:\.\d+)?)"


def refs_of(text: str) -> list:
    """The code references a calculation line cites, as the Ref column writes them ("3.7.7", "Table 3.8")."""
    out = []
    for m in _REF.finditer(text):
        r = m.group(0).strip().replace("BS 8110 ", "").replace("BS8110 ", "").replace("EN 1992-1-1 ", "")
        r = re.sub(r"^cl(?:ause)?\.?\s*", "", r.replace("ACI 318-19 ", ""))
        r = re.sub(r"[Ee]xpression\s*\(?(\d+\.\d+[a-z]?)\)?", r"Exp. \1", r)
        if r not in out:
            out.append(r)
    return out


_CL = r"(?:(?:EN\s?\d{4}(?:-\d-\d)?|ACI\s?318M?(?:-\d{2})?)\s+)?(?:cl\.?\s*\d+(?:\.\d+)+(?:\(\d+\))?|[Ee]xpression\s*\(?\d+\.\d+[a-z]?\)?)"


def strip_refs(text: str) -> str:
    """The line without its bracketed references (they go to the Ref column); other brackets stay, less any clause
    number among their working."""
    t = _PURE_REF.sub("", text)
    t = re.sub(r"\(\s*" + _CL + r"\s*[,;]\s*", "(", t)
    t = re.sub(r"\s*[,;]\s*" + _CL + r"(?=\s*\))", "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def output_of(text: str) -> tuple:
    """(what the Output column says, its tone) for a calculation line: the bars it provides, or OK / NOT OK where it
    compares a value with its limit, or a classification; ("", "") when the line is working only."""
    t = text.replace("−", "-")
    m = re.search(r"\bprovide\s+(.+?)(?:\s\(|,|;|$)", t)
    if m:
        return m.group(1).strip().replace(" links at ", " links @ "), "out"
    m = re.search(r"(?:->|→)\s*(.+?)(?:\s\(|,|;|$)", t)
    if m and re.search(r"[YRT]\d", m.group(1)):
        return m.group(1).strip(), "out"
    m = re.search(r"allowed\s+" + _NUM + r".*?actual[^=]*=\s*" + _NUM, t)
    if m:
        return ("OK", "ok") if float(m.group(2)) <= float(m.group(1)) else ("NOT OK", "bad")
    # a computed value against its limit: the value is a number standing on its own (with its unit), never a
    # coefficient of a symbol ("0.05h ≤ 20 mm" is a rule, not a check)
    m = re.search(r"(?<![\w.])" + _NUM + r"(?![\w.])\s*(?:[^\d≤<>=]{0,14})(≤|<=|<|against)\s*(?:[A-Za-z_,' ]{0,10}=\s*)?"
                  + _NUM + r"(?![\w])", t) or \
        re.search(r"(?<![\w.])" + _NUM + r"(?![\w.])\s*(?:[^\d≤<>=]{0,14})(≤|<=|<|against)(\s*)(?=[^;]*?=\s*-?\d)", t)
    if m:
        a = float(m.group(1))
        b = float(m.group(3)) if m.group(3).strip() else None
        rhs = re.split(r"[,;]\s|\s\(|:\s", t[m.end(2):], maxsplit=1)[0]
        last = re.findall(r"=\s*" + _NUM + r"(?![\w.])", rhs)
        if last:
            b = float(last[-1])
        if b is None:
            return "", ""
        if re.search(r":\s*short\b", t):
            return "Short", "out"
        return ("OK", "ok") if a <= b + 1e-9 else ("NOT OK", "bad")
    if re.search(r":\s*slender\b", t):
        return "Slender", "out"
    if re.search(r":\s*short\b", t):
        return "Short", "out"
    if re.search(r"does not pass|fails?\b", t, re.I):
        return "NOT OK", "bad"
    return "", ""


def rows_of(lines: list) -> list:
    """Calculation lines as sheet rows (ref, text, output, tone, indent)."""
    out = []
    for raw in lines or []:
        indent = len(raw) - len(raw.lstrip(" "))
        text = raw.strip()
        if not text:
            continue
        o, tone = output_of(text)
        plain = strip_refs(text)
        tex = line_to_math(plain)
        if "$" in tex and not check(tex):
            tex = plain.replace("$", r"\$")                   # a line that cannot be typeset is set as words
        out.append(("row", "\n".join(refs_of(text)), tex, o, tone, 1 if indent >= 4 else 0))
    return out


# --- the set ------------------------------------------------------------------------------------------------------

def build(project, results: dict, basis, stale: Optional[str] = None) -> dict:
    """The calculation set as sections of rows: {"sections": [(title, part, [items])], "status": ...}."""
    from . import calcsketch as sk
    from . import loads as loads_mod
    info = getattr(project, "info", None) or {}
    el = results.get("elements") or {}
    counts = results.get("counts") or {}
    failed = []
    for lv in results.get("levels", []):
        failed += [f"{b['id']} ({lv['name'].replace(' framing', '')})" for b in lv.get("beams", []) if not b.get("ok")]
        failed += [f"{c['id']} ({lv['name'].replace(' framing', '')})" for c in lv.get("columns", []) if not c.get("ok")]
    for lvs in el.get("slabs", []):
        failed += [f"{p['id']}" for p in lvs.get("panels", []) if not p.get("ok")]
    failed += [f"{f.get('ref') or f.get('type')}" for f in el.get("footings", []) if f.get("ok") is False]
    failed += [f"stair {s['type']}" for s in el.get("stairs", []) if not s.get("ok")]
    sections = []
    from .codes import code_of
    code = code_of(basis)
    ec = code == "ec2"
    aci = code == "aci318"
    lk_ = "Y" if (ec or aci) else "R"                       # links: B500 / Grade 420 under EC2 / ACI, mild steel under BS

    # 1. design basis
    rows = _ec2_basis_rows(basis) if ec else _aci_basis_rows(basis) if aci else [("h2", "Codes of practice"),
            ("row", "", "Structural use of concrete: BS 8110-1:1997 (design), BS 8110-2:1985 where cited.", "", "", 0),
            ("row", "", "Loading: BS 6399-1:1996 (dead and imposed), BS 6399-3:1988 (imposed roof).", "", "", 0),
            ("row", "", "Reinforcement: BS 4449:2005 (high yield), BS 8666:2005 (scheduling, bending).", "", "", 0),
            ("row", "", "Foundations: BS 8004:1986.", "", "", 0),
            ("h2", "Materials"),
            ("row", "", f"Concrete: grade C{basis.fcu:g}, fcu = {basis.fcu:g} N/mm²; density {basis.concrete_density:g} kN/m³",
             f"fcu = {basis.fcu:g}", "out", 0),
            ("row", "", f"Main bars: high yield (Y), fy = {basis.fy:g} N/mm²", f"fy = {basis.fy:g}", "out", 0),
            ("row", "", f"Links: mild steel (R), fyv = {basis.fyv:g} N/mm²", f"fyv = {basis.fyv:g}", "out", 0),
            ("row", "", "Design strengths as the calculations use them: reinforcement 0.87fy; concrete in flexure "
                        "0.45fcu (simplified stress block)", "", "", 0),
            ("h2", "Nominal cover to all reinforcement (including links)"),
            ("row", "3.3", f"Slabs {basis.cover_slab:g} mm; beams {basis.cover_beam:g} mm; columns {basis.cover_column:g} mm; "
                           f"foundations {basis.cover_foundation:g} mm (cast against blinding)",
             "", "", 0),
            ("note", "Engineer to confirm the covers against the exposure condition and fire resistance required "
                     "(BS 8110-1 Tables 3.3 and 3.4) for this building."),
            ("h2", "Analysis and design assumptions"),
            ("row", "2.4.3", "Ultimate limit state: 1.4Gk + 1.6Qk. Serviceability by span/effective depth ratios.",
             "", "", 0),
            ("row", "3.2.1.2.2", "Pattern loading: alternate and adjacent spans loaded with 1.4Gk + 1.6Qk, the others with "
                                 "1.0Gk; members designed for the envelope.", "", "", 0),
            ("row", "", "The frame is analysed in three dimensions in STAAD.Pro (beams and columns as line members, the "
                        "slabs as plates meshed to the beams); columns pinned at foundation level; beams pinned at their "
                        "discontinuous ends.", "", "", 0),
            ("note", "Lateral loads (wind, BS 6399-2) are not included in the analysis: the structure is taken as braced "
                     "against sway by its walls. Engineer to confirm, or provide a lateral load analysis."),
            ("h2", "Heights and ground"),
            ("row", "", f"Floor to floor {basis.storey_height:g} m"
                        + (f" (storeys: {', '.join(f'{h:g}' for h in basis.storey_heights)} m)" if basis.storey_heights else "")
                        + f"; top of footings {basis.foundation_depth:g} m below the ground floor; ground floor "
                          f"{basis.ground_above_ngl:g} m above natural ground.", "", "", 0),
            ("row", "", f"Allowable bearing pressure of the ground {basis.bearing:g} kN/m² (from the site investigation)",
             f"{basis.bearing:g} kN/m²", "out", 0)]
    if el.get("foundation", {}).get("system") == "piles" or any(f.get("kind") == "pile cap" for f in el.get("footings", [])):
        rows.append(("row", "", f"Piles: {basis.pile_dia:g} mm diameter, safe working load {basis.pile_capacity:g} kN each "
                                "(from the site investigation)", "", "", 0))
    sections.append(("1  Design basis", "Design basis", rows))

    # 2. loads
    rows = [("h2", "Dead loads (Gk)"),
            ("row", "", f"Reinforced concrete {basis.concrete_density:g} kN/m³; slab self-weight = h × {basis.concrete_density:g}",
             "", "", 0),
            ("row", "", f"Finishes (screed and floor finish) {basis.finishes:g} kN/m²", f"{basis.finishes:g} kN/m²", "out", 0),
            ("row", "BS 6399-1", f"Partitions (uniformly distributed allowance) {basis.partitions:g} kN/m²",
             f"{basis.partitions:g} kN/m²", "out", 0),
            ("row", "", f"Blockwalls (225 sandcrete, plastered both faces) {basis.wall_load:g} kN/m² of wall face; on the "
                        "beams under them: wall load × (storey height − beam depth)", f"{basis.wall_load:g} kN/m²", "out", 0),
            ("row", "", f"Roof (covering and its supports) {basis.roof_dead:g} kN/m²", f"{basis.roof_dead:g} kN/m²", "out", 0),
            ("h2", "Imposed loads (Qk)"),
            ("row", "BS 6399-1\nTable 1", "Floors, by use (each slab panel takes the use of the rooms on it):", "", "", 0)]
    if ec:
        rows = [(r[0], r[1].replace("BS 6399-1\nTable 1", "EN 1991-1-1\nTable 6.2").replace("BS 6399-1", "EN 1991-1-1"),
                 *r[2:]) if r[0] == "row" else r for r in rows]
    if aci:
        rows = [(r[0], r[1].replace("BS 6399-1\nTable 1", "ASCE 7\nTable 4.3-1").replace("BS 6399-1", "ASCE 7"), *r[2:])
                if r[0] == "row" else ("h2", r[1].replace("(Gk)", "(D)").replace("Imposed loads (Qk)", "Live loads (L)"))
                for r in rows]
    for key in loads_mod.ORDER:
        label, q, _words, ref = loads_mod.USES[key]
        if key in ("roof", "default"):
            continue
        rows.append(("row", "" if (ec or aci) else (ref.replace("Table 1 ", "") if ref else ""), f"{label}", f"{q:g} kN/m²",
                     "out", 1))
    rows += [("row", "", f"Not labelled on the plans: {basis.imposed:g} kN/m² (design basis)", f"{basis.imposed:g} kN/m²", "out", 1),
             ("row", "EN 1991-1-1" if ec else "ASCE 7" if aci else "BS 6399-3", f"Roof: {basis.roof_imposed:g} kN/m²", f"{basis.roof_imposed:g} kN/m²", "out", 1),
             ("row", "", "Staircases: 3.0 kN/m²", "3.0 kN/m²", "out", 1)]
    if ec:
        rows.append(("note", "Imposed loads are the values Studio uses for each use (those of BS 6399-1 Table 1), taken "
                             "as the characteristic qk of the matching EN 1991-1-1 category. Engineer to confirm each "
                             "against Table 6.2 of the UK National Annex to EN 1991-1-1 for this building."))
    if aci:
        rows.append(("note", "Live loads are the values Studio uses for each use (those of BS 6399-1 Table 1). Engineer "
                             "to confirm each against ASCE/SEI 7 Table 4.3-1 for this building (stairs and exits there "
                             "are 4.79 kN/m², against the 3.0 kN/m² used)."))
    sections.append(("2  Loads", "Loads", rows))

    # 3. analysis
    model = results.get("model") or {}
    tot = results.get("totals") or {}
    rows = [("h2", "The STAAD.Pro model"),
            ("row", "", f"{model.get('members', 0)} members, {model.get('joints', 0)} joints, {model.get('plates', 0)} plates, "
                        f"{model.get('supports', 0)} supports (pinned)", "", "", 0),
            ("row", "", "Load cases: 1 dead (self-weight, finishes, partitions, walls, roof), 2 imposed; combinations at "
                        + ("1.35Gk + 1.5Qk (EN 1990 expression 6.10, UK NA)" if ec else
                           "1.2D + 1.6L (ACI 318-19 Table 5.3.1)" if aci else "1.4Gk + 1.6Qk") + " with every bay loaded"
                        + (f", and {len(model.get('patterns') or [])} pattern arrangements: "
                           + "; ".join(model.get("patterns") or []) if model.get("patterns") else ""), "", "", 0)]
    gap = re.compile(r"not in the model|no beam|has no|missing|not carried", re.I)
    for n in results.get("notes") or []:
        if gap.search(n):
            rows.append(("note", f"{n}. Engineer to resolve before approval."))
        else:
            rows.append(("row", "", n, "", "", 0))
    rows += [("row", "", f"Total load at the foundations: dead {tot.get('dead', 0):,} kN, imposed {tot.get('imposed', 0):,} kN, "
                         f"ultimate {tot.get('uls', 0):,} kN", f"{tot.get('uls', 0):,} kN", "out", 0),
             ("h2", "Support reactions (kN)"),
             ("table", ("Support", "Joint", "Dead Gk", "Imposed Qk", "Ultimate"),
              [(r["ref"], r["joint"], _fy(r.get("dead")), _fy(r.get("imposed")), _fy(r.get("uls")))
               for r in results.get("reactions", [])], (40, 22, 30, 30, 30))]
    # a key plan of each framing level: where every member named in the calculations is
    try:
        g = project.grid
        an = project.analysis()
        xs, ys = [a.pos for a in g.v], [a.pos for a in g.h]
        for k, lv in enumerate(project.levels):
            cols, bms = an[k]["columns"], an[k]["beams"]
            if not (cols or bms):
                continue
            px = [c["x"] for c in cols] + [v for b_ in bms for v in (b_["a"][0], b_["b"][0])]
            py = [c["y"] for c in cols] + [v for b_ in bms for v in (b_["a"][1], b_["b"][1])]
            aspect = (max(py) - min(py)) / max(max(px) - min(px), 1.0)
            hk = max(50.0, min(190.0, (X_OUT - X_CALC - 24) * aspect + 24))
            rows.append(("h2", f"Key plan: {lv.ga.name} framing"))
            rows.append(("fig", hk, lambda ax, x, y, w, h, cols=cols, bms=bms:
                         sk.key_plan(ax, x, y, w, h, g, {}, cols, bms)))
    except Exception:                                       # noqa: BLE001 - the sheets stand without the key plans
        pass
    sections.append(("3  Analysis", "Analysis", rows))

    # 4. slabs
    rows = []
    for lvs in el.get("slabs", []):
        rows.append(("h2", f"{lvs['name']} slabs"))
        for p in lvs.get("panels", []):
            rows.append(("h3", f"Panel {p['id']}: {p['lx'] / 1000:.2f} × {p['ly'] / 1000:.2f} m, h = {p['h']} mm, "
                               f"{p.get('use') or ''} (qk {p.get('qk', 0):g} kN/m²)"))
            rows.append(("fig", 40.0, lambda ax, x, y, w, h, p={**p, "code": code}: sk.slab(ax, x, y, w, h, p)))
            rows += rows_of(p.get("calc"))
            rows.append(_adopt(p.get("ok"), f"h = {p['h']}: B1 {p.get('b1', '')}, B2 {p.get('b2', '')}", p.get("problems")))
    if rows:
        sections.append(("4  Slabs", "Slabs", rows))

    # 5. beams
    rows = []
    ends = {}                                   # how the analysis held each beam's ends (from the GA)
    try:
        for lv_, ga in zip(project.levels, project.analysis()):
            for gb in ga["beams"]:
                ends[(lv_.ga.plan_id, gb["key"])] = {"cont_a": gb.get("cont_a"), "cont_b": gb.get("cont_b"),
                                                     "cantilever": gb.get("cantilever")}
    except Exception:                           # noqa: BLE001 - drawn with pins then
        pass
    for lv in results.get("levels", []):
        if not lv.get("beams"):
            continue
        rows.append(("h2", f"{lv['name']} beams"))
        for b in lv["beams"]:
            f = b.get("forces") or {}
            rows.append(("h3", f"Beam {b['id']}: {b['from']} to {b['to']}, span {b['span'] / 1000:.2f} m, "
                               f"{b['section'][0]} × {b['section'][1]} mm"))
            bg = {**b, **ends.get((lv.get("plan_id"), b["key"]), {})}
            rows.append(("fig", sk.beam_height(bg), lambda ax, x, y, w, h, b=bg: sk.beam(ax, x, y, w, h, b)))
            rows.append(("row", "STAAD", f"Design forces (envelope of the load arrangements): support moments "
                                         f"{f.get('m_start', 0):g} / {f.get('m_end', 0):g} kNm, span moment "
                                         f"{f.get('m_span', 0):g} kNm, shear {f.get('v', 0):g} kN", "", "", 0))
            rows += rows_of(b.get("calc"))
            lk = b.get("links") or {}
            adopt = (f"{b['section'][0]} × {b['section'][1]}: top {_bars(b.get('top_start'))} / {_bars(b.get('top_end'))}, "
                     f"bottom {_bars(b.get('bottom'))}" + (f", {lk_}{int(lk['dia'])} @ {int(lk['spacing'])}" if lk else ""))
            rows.append(_adopt(b.get("ok"), adopt, b.get("problems")))
    if rows:
        sections.append(("5  Beams", "Beams", rows))

    # 6. columns
    rows = []
    for lv in results.get("levels", []):
        if not lv.get("columns"):
            continue
        rows.append(("h2", f"Columns under the {lv['name'].lower()}"))
        for c in lv["columns"]:
            rows.append(("h3", f"Column {c['id']} at {c['ref']}: {c['section'][0]} × {c['section'][1]} mm, "
                               f"{c.get('length', 0):,} mm long"))
            rows.append(("fig", 38.0, lambda ax, x, y, w, h, c=c: sk.column(ax, x, y, w, h, c, basis.cover_column, lk_)))
            rows += rows_of(c.get("calc"))
            lk = c.get("links") or {}
            rows.append(_adopt(c.get("ok"), f"{c['section'][0]} × {c['section'][1]}: {_bars(c.get('bars'))}"
                               + (f", {lk_}{int(lk['dia'])} @ {int(lk['spacing'])}" if lk else ""), c.get("problems")))
    if rows:
        sections.append(("6  Columns", "Columns", rows))

    # 7. foundations
    ground_cols = {c["ref"]: tuple(c["section"]) for c in (results.get("levels") or [{}])[0].get("columns", [])}
    fdn = el.get("foundation") or {}
    rows = []
    if fdn:
        rows.append(("h2", "The foundation system"))
        rows += rows_of(fdn.get("calc"))
        for n in fdn.get("notes") or []:
            rows.append(("row", "", n, "", "", 0))
    for f in el.get("footings", []):
        name = {"pad": "Pad", "rectangular pad": "Rectangular pad", "strap footing": "Strap footing",
                "strap beam": "Strap beam", "ground beam": "Ground beam"}.get(f.get("kind"), (f.get("kind") or "Footing").capitalize())
        rows.append(("h3", f"{name} {f.get('type') or ''} under {f.get('ref') or f.get('under') or ''}: {f.get('size', '')}"
                           .replace("  ", " ")))
        if f.get("kind") == "pad":
            col = ground_cols.get(f.get("ref"), (225, 225))
            rows.append(("fig", 40.0, lambda ax, x, y, w, h, f=f, col=col: sk.pad(ax, x, y, w, h, f, col)))
        rows += rows_of(f.get("calc"))
        rows.append(_adopt(f.get("ok", True), f"{f.get('size', '')}" + (f", {f['bars']}" if f.get("bars") else ""),
                           f.get("problems")))
    if rows:
        sections.append(("7  Foundations", "Foundations", rows))

    # 8. staircases
    rows = []
    for s in el.get("stairs", []):
        rows.append(("h2", f"Staircase {s['type']}: {s.get('kind', '')}, {s.get('count', 1)} No (at {', '.join(s.get('at') or [])})"))
        for fl in s.get("flights") or []:
            rows.append(("fig", 34.0, lambda ax, x, y, w, h, s=s, fl=fl: sk.flight(ax, x, y, w, h, s, fl)))
        rows += rows_of(s.get("calc"))
        rows.append(_adopt(s.get("ok"), f"waist {s.get('waist')} mm, main {s.get('main', '')}, distribution {s.get('dist', '')}",
                           s.get("problems")))
    if rows:
        sections.append(("8  Staircases", "Staircases", rows))

    # 9. schedules
    rows = []
    for lv in results.get("levels", []):
        if lv.get("beams"):
            rows.append(("h2", f"{lv['name']}: beam schedule"))
            rows.append(("table", ("Beam", "From–to", "Size", "Top (start)", "Bottom", "Top (end)", "Links", ""),
                         [(b["id"], f"{b['from']}–{b['to']}", f"{b['section'][0]}×{b['section'][1]}", _bars(b.get("top_start")),
                           _bars(b.get("bottom")), _bars(b.get("top_end")),
                           (f"{lk_}{int(b['links']['dia'])}@{int(b['links']['spacing'])}" if b.get("links") else ""),
                           "OK" if b.get("ok") else "FAILS") for b in lv["beams"]],
                         (17, 32, 20, 22, 22, 22, 22, 25)))
    for lv in results.get("levels", []):
        if lv.get("columns"):
            rows.append(("h2", f"Columns under the {lv['name'].lower()}: column schedule"))
            rows.append(("table", ("Column", "Grid", "Size", "N (kN)", "Bars", "Links", ""),
                         [(c["id"], c["ref"], f"{c['section'][0]}×{c['section'][1]}", f"{(c.get('forces') or {}).get('N', 0):g}",
                           _bars(c.get("bars")), (f"{lk_}{int(c['links']['dia'])}@{int(c['links']['spacing'])}" if c.get("links") else ""),
                           "OK" if c.get("ok") else "FAILS") for c in lv["columns"]],
                         (20, 22, 24, 24, 28, 30, 34)))
    if rows:
        sections.append(("9  Schedules", "Schedules", rows))

    # appendix: the STAAD input
    std_text = ""
    try:
        std = Path(results.get("std") or "")
        if std.is_file():
            std_text = std.read_text(encoding="latin-1", errors="replace")
    except OSError:
        std_text = ""
    if std_text:
        sections.append(("Appendix A  STAAD.Pro input", "Appendix A: STAAD.Pro input",
                         [("row", "", "The analysis model as run (STAAD.Pro command file). The full output report is kept "
                                      "with the project.", "", "", 0), ("mono", std_text.splitlines())]))

    status = None
    if stale:
        status = f"NOT FOR APPROVAL: {stale}"
    elif failed:
        status = f"NOT FOR APPROVAL: {len(failed)} member{'s' if len(failed) != 1 else ''} fail the design"
    return {"sections": sections, "status": status, "failed": failed, "info": info, "ran": results.get("ran"),
            "counts": counts, "title": info.get("title") or project.sheet.source.stem, "code": code}


# what the sheets say the design is to, by code: (footer and PDF subject, cover "Design code", cover "Loading")
CODE_TEXT = {
    "bs8110": ("BS 8110-1:1997", "BS 8110-1:1997 Structural use of concrete", "BS 6399-1:1996, BS 6399-3:1988"),
    "ec2": ("Eurocode 2 (EN 1992-1-1:2004, UK NA)",
            "EN 1992-1-1:2004 Eurocode 2: Design of concrete structures, with the UK National Annex",
            "EN 1990:2002 and EN 1991-1-1:2002, with their UK National Annexes"),
    "aci318": ("ACI 318-19 (SI)",
               "ACI 318-19 Building Code Requirements for Structural Concrete (SI units, ACI 318M-19)",
               "ACI 318-19 Table 5.3.1 combinations; load values to be confirmed against ASCE/SEI 7"),
}


def _aci_basis_rows(basis) -> list:
    """The design basis of an ACI 318 project. The clause numbers are written from knowledge of ACI 318-19 (SI), to be
    checked against the office's copy."""
    from .aci318 import Materials
    m = Materials(basis.fck, basis.fyk, basis.fywk)
    return [
        ("h2", "Codes of practice"),
        ("row", "", "Structural concrete: ACI 318-19, Building Code Requirements for Structural Concrete, SI units "
                    "(ACI 318M-19).", "", "", 0),
        ("row", "", "Load combinations: ACI 318-19 Chapter 5; load values to ASCE/SEI 7 (see the loads).", "", "", 0),
        ("row", "", "Reinforcement: deformed bars to ASTM A615M / A706M, Grade 420; scheduling and bending as BS 8666:2005 "
                    "(the office's practice), bend diameters at least those of ACI 318-19 cl 25.3.", "", "", 0),
        ("row", "", "Foundations: footings sized from the allowable bearing pressure under service loads (cl 13.3.1.1); "
                    "the bearing pressure is the site investigation's.", "", "", 0),
        ("h2", "Materials"),
        ("row", "19.2.1", f"Concrete: specified compressive strength f'c = {m.fc:g} MPa (cylinder), normalweight (λ = 1.0); "
                          f"density {basis.concrete_density:g} kN/m³", f"f'c = {m.fc:g}", "out", 0),
        ("row", "", f"Main bars: Grade {m.fy:g} deformed (Y), fy = {m.fy:g} MPa", f"fy = {m.fy:g}", "out", 0),
        ("row", "", f"Stirrups and ties: Grade {basis.fywk:g} deformed (Y), fyt = {basis.fywk:g} MPa", f"fyt = {basis.fywk:g}",
         "out", 0),
        ("row", "Table 21.2.1\nTable 21.2.2", "Strength reduction factors: φ = 0.90 tension-controlled, 0.65 "
                                             "compression-controlled (tied), between by εt; 0.75 shear; 0.60 plain "
                                             "concrete; 0.65 bearing", "", "", 0),
        ("row", "22.2.2", f"Rectangular stress block 0.85f'c over a = β1c, β1 = {m.beta1:.2f}, εcu = 0.003; "
                          f"Ec = 4700√f'c = {m.Ec:.0f} MPa (cl 19.2.2.1)", "", "", 0),
        ("h2", "Specified cover to the outermost reinforcement (stirrups and ties included)"),
        ("row", "20.5.1.3", f"Slabs {basis.cover_slab:g} mm; beams {basis.cover_beam:g} mm; columns {basis.cover_column:g} mm; "
                            f"foundations {basis.cover_foundation:g} mm", "", "", 0),
        ("note", "ACI 318-19 Table 20.5.1.3.1 minimum covers: not exposed to weather or in contact with the ground, slabs "
                 "20 mm, beams and columns 40 mm; cast against and permanently in contact with the ground 75 mm. "
                 "Engineer to confirm the covers against the exposure and the fire resistance required."),
        ("h2", "Analysis and design assumptions"),
        ("row", "Table 5.3.1", "Factored loads: U = 1.2D + 1.6L, not less than 1.4D. Serviceability by the minimum "
                               "thicknesses of Tables 7.3.1.1, 8.3.1.2 and 9.3.1.1, else by computed deflections "
                               "(cl 24.2) against l/240 (Table 24.2.2).", "", "", 0),
        ("row", "6.4", "Arrangement of live load: all spans loaded with 1.2D + 1.6L, and alternate spans loaded, the "
                       "others with 1.2D; members designed for the envelope.", "", "", 0),
        ("row", "", "The frame is analysed in three dimensions in STAAD.Pro (beams and columns as line members, the "
                    "slabs as plates meshed to the beams), an elastic analysis (cl 6.6); columns pinned at foundation "
                    "level; beams pinned at their discontinuous ends.", "", "", 0),
        ("row", "6.6.4", "Columns: nonsway (braced), k = 1.0; slenderness to cl 6.2.5, moment magnification to cl 6.6.4.5 "
                         "with M1/M2 from the analysis; biaxial bending by Bresler's reciprocal load method.", "", "", 0),
        ("row", "8.2.1", "Two-way slabs from the STAAD.Pro plate moments (Wood-Armer); one-way slabs by the approximate "
                         "moments of cl 6.5.", "", "", 0),
        ("note", "Lateral loads (wind and earthquake, ASCE/SEI 7) are not included in the analysis: the structure is "
                 "taken as braced against sway by its walls, and no seismic detailing (Chapter 18) is provided. Engineer "
                 "to confirm, or provide a lateral load analysis."),
        ("note", "The ACI clause numbers in these calculations are those of ACI 318-19 as Oracle Studio has them; engineer "
                 "to check them against the office's copy."),
        ("h2", "Heights and ground"),
        ("row", "", f"Floor to floor {basis.storey_height:g} m"
                    + (f" (storeys: {', '.join(f'{h:g}' for h in basis.storey_heights)} m)" if basis.storey_heights else "")
                    + f"; top of footings {basis.foundation_depth:g} m below the ground floor; ground floor "
                      f"{basis.ground_above_ngl:g} m above natural ground.", "", "", 0),
        ("row", "", f"Allowable bearing pressure of the ground {basis.bearing:g} kN/m² (from the site investigation)",
         f"{basis.bearing:g} kN/m²", "out", 0)]


def _ec2_basis_rows(basis) -> list:
    """The design basis of a Eurocode 2 project. The clause numbers are written from knowledge of EN 1992-1-1:2004
    and its UK NA, to be checked against the office's copies."""
    from .detailing.sheet import _cube
    fck, fyk, fywk = basis.fck, basis.fyk, basis.fywk
    return [
        ("h2", "Codes of practice"),
        ("row", "", "Design of concrete structures: EN 1992-1-1:2004 (Eurocode 2) with the UK National Annex.", "", "", 0),
        ("row", "", "Basis of design and combinations: EN 1990:2002 with the UK National Annex.", "", "", 0),
        ("row", "", "Actions: EN 1991-1-1:2002 (densities, self-weight, imposed loads) with the UK National Annex.", "", "", 0),
        ("row", "", "Reinforcement: BS 4449:2005 grade B500 (to EN 10080), BS 8666:2005 (scheduling, bending).", "", "", 0),
        ("row", "", "Foundations: EN 1997-1 (geotechnical design) for the ground; the allowable bearing pressure below "
                    "is the site investigation's presumed value, checked under characteristic (service) loads.", "", "", 0),
        ("h2", "Materials"),
        ("row", "Table 3.1", f"Concrete: class C{fck:g}/{_cube(fck):g}, fck = {fck:g} N/mm² (cylinder); density "
                             f"{basis.concrete_density:g} kN/m³", f"fck = {fck:g}", "out", 0),
        ("row", "", f"Main bars: B500 high yield (Y), fyk = {fyk:g} N/mm²", f"fyk = {fyk:g}", "out", 0),
        ("row", "", f"Links: B500 high yield (Y), fywk = {fywk:g} N/mm²", f"fywk = {fywk:g}", "out", 0),
        ("row", "2.4.2.4\n3.1.6", f"Partial factors (UK NA): γc = 1.5, γs = 1.15; αcc = 0.85 (flexure and axial load). "
                                   f"fcd = αcc fck/γc = {0.85 * fck / 1.5:.2f} N/mm², fyd = fyk/γs = {fyk / 1.15:.0f} N/mm²",
         "", "", 0),
        ("row", "3.1.7", "Rectangular stress block: λ = 0.8, η = 1.0 (fck ≤ 50); K' = 0.167 (redistribution not "
                         "taken)", "", "", 0),
        ("h2", "Nominal cover to all reinforcement (including links)"),
        ("row", "4.4.1", f"Slabs {basis.cover_slab:g} mm; beams {basis.cover_beam:g} mm; columns {basis.cover_column:g} mm; "
                         f"foundations {basis.cover_foundation:g} mm (cast against blinding)", "", "", 0),
        ("note", "Engineer to confirm the covers: cnom = cmin + Δcdev, with cmin from the exposure class (EN 1992-1-1 "
                 "Table 4.1 and BS 8500-1) and the fire resistance required (EN 1992-1-2) for this building."),
        ("h2", "Analysis and design assumptions"),
        ("row", "EN 1990\nExp. 6.10", "Ultimate limit state: 1.35Gk + 1.5Qk (UK NA). Serviceability by span/effective "
                                     "depth ratios (EN 1992-1-1 cl 7.4.2).", "", "", 0),
        ("row", "5.1.3", "Load arrangements (UK NA): all spans loaded with 1.35Gk + 1.5Qk, and alternate spans loaded "
                         "with 1.35Gk + 1.5Qk, the others with 1.35Gk; members designed for the envelope.", "", "", 0),
        ("row", "", "The frame is analysed in three dimensions in STAAD.Pro (beams and columns as line members, the "
                    "slabs as plates meshed to the beams); columns pinned at foundation level; beams pinned at their "
                    "discontinuous ends.", "", "", 0),
        ("row", "5.8", "Columns: braced; slenderness to cl 5.8.3.1, second order effects by nominal curvature (cl 5.8.8), "
                       "geometric imperfections to cl 5.2.", "", "", 0),
        ("row", "", "Slabs: moments from the two-way and one-way coefficients UK Eurocode practice uses (those of BS 8110 "
                    "Tables 3.14 and 3.12), checked against the STAAD.Pro plate moments; resistance to EN 1992-1-1.",
         "", "", 0),
        ("note", "Lateral loads (wind, EN 1991-1-4) are not included in the analysis: the structure is taken as braced "
                 "against sway by its walls. Engineer to confirm, or provide a lateral load analysis."),
        ("note", "The Eurocode clause numbers in these calculations are those of EN 1992-1-1:2004 and its UK National "
                 "Annex as Oracle Studio has them; engineer to check them against the current editions."),
        ("h2", "Heights and ground"),
        ("row", "", f"Floor to floor {basis.storey_height:g} m"
                    + (f" (storeys: {', '.join(f'{h:g}' for h in basis.storey_heights)} m)" if basis.storey_heights else "")
                    + f"; top of footings {basis.foundation_depth:g} m below the ground floor; ground floor "
                      f"{basis.ground_above_ngl:g} m above natural ground.", "", "", 0),
        ("row", "", f"Allowable bearing pressure of the ground {basis.bearing:g} kN/m² (from the site investigation)",
         f"{basis.bearing:g} kN/m²", "out", 0)]


def _fy(r) -> str:
    v = (r or {}).get("fy")
    return f"{abs(v):,.1f}" if v is not None else ""


def _bars(b) -> str:
    return (b or {}).get("text", "") if isinstance(b, dict) else ""


def _adopt(ok, what: str, problems=None):
    if ok is False:
        text = "Fails: " + "; ".join(problems or ["see above"])
        return ("adopt", text, "NOT OK", "bad")
    return ("adopt", f"Adopt {what}", "OK", "ok")


# --- the PDF ------------------------------------------------------------------------------------------------------

class _Measure:
    def __init__(self):
        import matplotlib
        from matplotlib.font_manager import FontProperties
        from matplotlib.textpath import TextToPath
        matplotlib.rcParams["mathtext.fontset"] = "stix"
        self.t2p = TextToPath()
        self.mcache = {}
        self.props = {}
        self.FontProperties = FontProperties
        self.cache = {}

    def width(self, text: str, size: float = FONT, bold: bool = False, mono: bool = False) -> float:
        """The printed width (mm): each character's advance, measured once per font (kerning is a fraction of a
        millimetre over a line, inside the columns' margins)."""
        if "$" in text and not mono:
            return self.math_width(text, size, bold)
        total = 0.0
        for ch in text:
            key = (ch, bold, mono)
            if key not in self.cache:
                fp = self.FontProperties(family="DejaVu Sans Mono" if mono else "STIXGeneral",
                                         weight="bold" if bold else "normal", size=100)
                probe = "$" if ch == "$" else ch
                w, _h, _d = self.t2p.get_text_width_height_descent("x" + probe + "x" if probe != " " else "x x", fp,
                                                                   ismath=False)
                wx, _h, _d = self.t2p.get_text_width_height_descent("xx", fp, ismath=False)
                self.cache[key] = (w - wx) / 100.0                       # per point of font size
            total += self.cache[key]
        return total * size * PT * 1.02

    def math_width(self, text: str, size: float = FONT, bold: bool = False) -> float:
        """The width (mm) of a line holding mathematics, as matplotlib typesets it."""
        key = (text, size, bold)
        if key not in self.mcache:
            fp = self.FontProperties(family="STIXGeneral", weight="bold" if bold else "normal", size=size)
            try:
                w, _h, _d = self.t2p.get_text_width_height_descent(text, fp, ismath=True)
            except Exception:                           # noqa: BLE001 - measured as words
                w = len(text) * size * 0.5
            self.mcache[key] = w * PT * 1.02
        return self.mcache[key]

    def wrap(self, text: str, width_mm: float, size: float = FONT, bold: bool = False) -> list:
        out = []
        for para in str(text).split("\n"):
            # a formula ($...$, with the punctuation round it) is one word: it is never broken
            words = re.findall(r"(?:[^\s$]*\$[^$]*\$[^\s$]*)+|\S+", para) or [""]
            cur = ""
            for w in words:
                trial = (cur + " " + w).strip()
                if self.width(trial, size, bold) <= width_mm or not cur:
                    cur = trial
                else:
                    out.append(cur)
                    cur = w
            out.append(cur)
        return out or [""]


def line_height(ln: str) -> float:
    """The height of a line of the sheet: taller where a fraction stands, a little where there are indices."""
    if "\\frac" in ln:
        return LINE * 1.75
    return LINE * 1.15 if "$" in ln else LINE


def _layout(sections: list, m: _Measure) -> list:
    """The sheets: [(section title, part, [drawing ops])], every op placed at its y (mm from the top)."""
    pages = []
    calc_w = X_OUT - X_CALC - 3.0
    out_w = RIGHT - X_OUT - 3.0
    ref_w = X_CALC - X_REF - 2.5
    for title, part, items in sections:
        ops, y = [], TOP_BODY + 2.0
        page_no = 0

        def new_page():
            nonlocal ops, y, page_no
            if ops or page_no == 0:
                pages.append((title, part, ops := []))
            y = TOP_BODY + 2.0
            page_no += 1
        new_page()
        ops.append(("h1", title.split("  ", 1)[-1] if "  " in title else title, y))
        y += 8.0
        i = 0
        while i < len(items):
            it = items[i]
            kind = it[0]
            if kind in ("h2", "h3"):
                size = 9.5 if kind == "h2" else FONT
                lines = m.wrap(it[1], RIGHT - X_CALC - 4, size, bold=True)
                need = len(lines) * LINE + (5.0 if kind == "h2" else 2.5) + 3 * LINE        # keep with what follows
                if i + 1 < len(items) and items[i + 1][0] == "fig":
                    need += items[i + 1][1] + 3.0                                           # and with its sketch
                if y + need > BOTTOM_BODY:
                    new_page()
                    ops.append(("cont", part, y))
                    y += 6.0
                y += 2.5 if kind == "h2" else 1.5
                for ln in lines:
                    ops.append((kind, ln, y))
                    y += LINE + (0.6 if kind == "h2" else 0)
                if kind == "h2":
                    ops.append(("rule", y - 1.0))
                    y += 1.0
            elif kind in ("row", "adopt"):
                if kind == "row":
                    _r, ref, text, out, tone, indent = it
                else:
                    _r, text, out, tone = it
                    ref, indent = "", 0
                bold = kind == "adopt"
                tl = m.wrap(text, calc_w - indent * 4, FONT, bold)
                rl = [x for r_ in ref.split("\n") for x in m.wrap(r_, ref_w, FONT - 0.5)] if ref else []
                ol = m.wrap(out, out_w, FONT, True) if out else []
                hs = [line_height(ln) for ln in tl]
                h = max(sum(hs), len(rl) * LINE, len(ol) * LINE, LINE) + 0.8
                if y + h > BOTTOM_BODY:
                    new_page()
                    ops.append(("cont", part, y))
                    y += 6.0
                ops.append(("row", y, rl, tl, ol, tone, indent, bold, hs))
                y += h
            elif kind == "fig":
                _f, fh, fn = it
                if y + fh + 2 > BOTTOM_BODY:
                    new_page()
                    ops.append(("cont", part, y))
                    y += 6.0
                ops.append(("fig", y + 1.0, fh, fn))
                y += fh + 3.0
            elif kind == "note":
                tl = m.wrap(it[1], X_OUT - X_CALC - 15, FONT, True)      # inside its box (bold prints a little wider than measured)
                h = len(tl) * LINE + 3.0
                if y + h > BOTTOM_BODY:
                    new_page()
                    y += 2.0
                ops.append(("note", y, tl, h))
                y += h + 1.5
            elif kind == "table":
                _t, head, body, widths = it
                scale = (RIGHT - X_CALC - 2) / sum(widths)
                ws = [w * scale for w in widths]
                rows_ = [head] + list(body)
                for k, row in enumerate(rows_):
                    if y + LINE + 1 > BOTTOM_BODY:
                        new_page()
                        ops.append(("cont", part, y))
                        y += 6.0
                        ops.append(("trow", y, head, ws, True))
                        y += LINE + 1
                        if k == 0:
                            continue
                    ops.append(("trow", y, row, ws, k == 0))
                    y += LINE + 1
            elif kind == "mono":
                # a listing, in two columns across the sheet (the Ref and Output columns are not used for it)
                lines = [ln.rstrip()[:80] for ln in it[1]]
                step = 2.9
                while lines:
                    rows = int((BOTTOM_BODY - y) // step)
                    if rows < 4:
                        new_page()
                        ops.append(("cont", part, y))
                        y += 6.0
                        continue
                    left, right, lines = lines[:rows], lines[rows:2 * rows], lines[2 * rows:]
                    for k in range(len(left)):
                        ops.append(("mono", left[k], right[k] if k < len(right) else "", y + k * step))
                    if lines:
                        new_page()
                        ops.append(("cont", part, y))
                        y += 6.0
                    else:
                        y += len(left) * step
            i += 1
    return pages


def render(cs: dict, path: Path, progress: Optional[Callable] = None) -> Path:
    """The calculation set as a PDF: the cover, the contents, then every section's sheets, numbered n of N."""
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams["mathtext.fontset"] = "stix"
    matplotlib.rcParams["font.family"] = "STIXGeneral"
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.patches import Rectangle

    m = _Measure()
    pages = _layout(cs["sections"], m)
    starts, seen = [], set()
    for n, (title, _part, _ops) in enumerate(pages):
        if title not in seen:
            seen.add(title)
            starts.append((title, n))
    n_contents = 1
    total = len(pages) + 1 + n_contents
    info = cs["info"]
    today = date.today().strftime("%d/%m/%Y")

    def page(fig_title=None):
        fig = plt.figure(figsize=(PAGE_W / 25.4, PAGE_H / 25.4))
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, PAGE_W)
        ax.set_ylim(PAGE_H, 0)
        ax.axis("off")
        return fig, ax

    def T(ax, x, y, s, size=FONT, bold=False, colour=INK, ha="left", va="top", mono=False, style="normal"):
        ax.text(x, y, s, fontsize=size, fontweight="bold" if bold else "normal", color=colour, ha=ha, va=va,
                family="DejaVu Sans Mono" if mono else "STIXGeneral", fontstyle=style)

    def header(ax, sheet, part, listing=False, list_top=48.0):
        ax.add_patch(Rectangle((LEFT, 10), RIGHT - LEFT, 30, fill=False, lw=0.8, ec=INK))
        for x in (118.0, 160.0):
            ax.plot([x, x], [10, 40], lw=0.5, color=INK)
        for y_ in (20.0, 30.0):
            ax.plot([LEFT, RIGHT], [y_, y_], lw=0.5, color=INK)
        cells = [((LEFT, 10), "Project", cs["title"]), ((118, 10), "Job no.", info.get("project_code") or ""),
                 ((160, 10), "Sheet", f"{sheet} of {total}"),
                 ((LEFT, 20), "Part of structure", part), ((118, 20), "Made by", info.get("drawn_by") or ""),
                 ((160, 20), "Date", info.get("drawn_date") or today),
                 ((LEFT, 30), "Location", info.get("location") or ""), ((118, 30), "Checked by", info.get("checked_by") or ""),
                 ((160, 30), "Date", info.get("checked_date") or "")]
        for (x, y_), label, val in cells:
            T(ax, x + 1.5, y_ + 1.2, label, 6, colour=GREY)
            w = (118 - LEFT if x == LEFT else (160 - 118 if x == 118 else RIGHT - 160)) - 3
            val = val if m.width(val, 8.5, True) <= w else val[: max(int(len(val) * w / max(m.width(val, 8.5, True), 1)) - 1, 1)] + "…"
            T(ax, x + 1.5, y_ + 4.6, val, 8.5, bold=True)
        # the column heads and rules
        ax.add_patch(Rectangle((LEFT, 42), RIGHT - LEFT, 6, fill=True, lw=0.6, ec=INK, fc="#eeeeee"))
        if listing:
            T(ax, (X_REF + RIGHT) / 2, 43.4, "Listing", 7.5, True, ha="center")
        else:
            T(ax, (X_REF + X_CALC) / 2, 43.4, "Ref", 7.5, True, ha="center")
            T(ax, (X_CALC + X_OUT) / 2, 43.4, "Calculations", 7.5, True, ha="center")
            T(ax, (X_OUT + RIGHT) / 2, 43.4, "Output", 7.5, True, ha="center")
        ax.add_patch(Rectangle((LEFT, 42), RIGHT - LEFT, BOTTOM_BODY + 2 - 42, fill=False, lw=0.8, ec=INK))
        for x in ((X_REF + RIGHT) / 2,) if listing else (X_CALC, X_OUT):
            ax.plot([x, x], [list_top if listing else 42, BOTTOM_BODY + 2], lw=0.5 if not listing else 0.3, color=INK)
        T(ax, LEFT, 287.5, f"Design to {CODE_TEXT[cs.get('code', 'bs8110')][0]}. Prepared with Oracle Studio from the design run of "
                           f"{_when(cs.get('ran'))}.", 6, colour=GREY)
        T(ax, RIGHT, 287.5, f"Sheet {sheet} of {total}", 6, colour=GREY, ha="right")
        if cs.get("status"):
            T(ax, PAGE_W / 2, 291.5, cs["status"], 7.5, True, RED, ha="center")
            ax.text(PAGE_W / 2, PAGE_H / 2, "NOT FOR APPROVAL", fontsize=46, color=RED, alpha=0.08, rotation=45,
                    ha="center", va="center", fontweight="bold")

    with PdfPages(path) as pdf:
        meta = pdf.infodict()
        meta["Title"] = f"{cs['title']}: structural design calculations"
        meta["Subject"] = f"Structural design calculations to {CODE_TEXT[cs.get('code', 'bs8110')][0]}"
        meta["Creator"] = "Oracle Studio"
        # the cover
        fig, ax = page()
        ax.add_patch(Rectangle((LEFT, 12), RIGHT - LEFT, 273, fill=False, lw=1.2, ec=INK))
        T(ax, PAGE_W / 2, 50, "STRUCTURAL DESIGN CALCULATIONS", 17, True, ha="center")
        T(ax, PAGE_W / 2, 64, cs["title"], 14, True, ha="center")
        if info.get("location"):
            T(ax, PAGE_W / 2, 74, info["location"], 11, ha="center")
        y = 98
        for label, val in (("Client", info.get("client")), ("Job number", info.get("project_code")),
                           ("Design code", CODE_TEXT[cs.get("code", "bs8110")][1]),
                           ("Loading", CODE_TEXT[cs.get("code", "bs8110")][2]),
                           ("Analysis", cs.get("analysis") or "STAAD.Pro (three-dimensional frame with slab plates)"),
                           ("Structure", _summary(cs)),
                           ("Calculations by", " ".join(x for x in (info.get("drawn_by"), info.get("drawn_date")) if x)),
                           ("Checked by", " ".join(x for x in (info.get("checked_by"), info.get("checked_date")) if x)),
                           ("Approved by", " ".join(x for x in (info.get("approved_by"), info.get("approved_date")) if x))):
            T(ax, 40, y, label, 9, colour=GREY)
            for k, ln in enumerate(m.wrap(val or "—", 105, 10, True)):
                T(ax, 84, y + k * 4.6, ln, 10, True)
            y += 4.6 * max(len(m.wrap(val or "—", 105, 10, True)), 1) + 4
        # the engineer's block and seal
        ax.add_patch(Rectangle((30, 205), 150, 62, fill=False, lw=0.8, ec=INK))
        ax.plot([105, 105], [205, 267], lw=0.6, color=INK)
        T(ax, 33, 208, "Responsible engineer", 8, colour=GREY)
        T(ax, 33, 214, info.get("engineer") or "", 10, True)
        T(ax, 33, 222, "COREN registration no.", 8, colour=GREY)
        T(ax, 33, 228, info.get("coren") or "", 10, True)
        T(ax, 33, 250, "Signature and date", 8, colour=GREY)
        ax.plot([33, 100], [262, 262], lw=0.5, color=INK)
        T(ax, 142.5, 208, "Seal / stamp", 8, colour=GREY, ha="center")
        T(ax, PAGE_W / 2, 276, f"{total} sheets · design run {_when(cs.get('ran'))}", 8, colour=GREY, ha="center")
        if cs.get("status"):
            T(ax, PAGE_W / 2, 190, cs["status"], 11, True, RED, ha="center")
            fails = cs.get("failed") or []
            if fails:
                for k, ln in enumerate(m.wrap("Failing: " + ", ".join(fails[:40]) + (" …" if len(fails) > 40 else ""), 150, 8)):
                    T(ax, PAGE_W / 2, 196 + k * 3.6, ln, 8, colour=RED, ha="center")
        pdf.savefig(fig)
        plt.close(fig)
        # the contents
        fig, ax = page()
        header(ax, 2, "Contents")
        T(ax, X_CALC + 2, TOP_BODY + 2, "Contents", 11, True)
        y = TOP_BODY + 12
        for title, n in starts:
            T(ax, X_CALC + 2, y, title, 9)
            T(ax, X_OUT + 2, y, f"Sheet {n + 3}", 9, True)
            y += 6
        pdf.savefig(fig)
        plt.close(fig)
        # the sheets
        for n, (title, part, ops) in enumerate(pages):
            fig, ax = page()
            sheet = n + 3
            monos = [op[3] for op in ops if op[0] == "mono"]
            header(ax, sheet, part, listing=bool(monos), list_top=(min(monos) - 1.5) if monos else 48.0)
            for op in ops:
                kind = op[0]
                if kind == "h1":
                    T(ax, X_CALC + 2, op[2], op[1].upper(), 11, True)
                elif kind == "cont":
                    T(ax, X_CALC + 2, op[2], f"{op[1]} (continued)", 8, colour=GREY, style="italic")
                elif kind == "h2":
                    T(ax, X_CALC + 2, op[2], op[1], 9.5, True)
                elif kind == "h3":
                    T(ax, X_CALC + 2, op[2], op[1], FONT, True)
                elif kind == "rule":
                    ax.plot([X_CALC + 2, X_OUT - 2], [op[1], op[1]], lw=0.4, color=INK)
                elif kind == "row":
                    _k, y, rl, tl, ol, tone, indent, bold, hs = op
                    for k, ln in enumerate(rl):
                        T(ax, X_REF + 1.5, y + k * LINE, ln, FONT - 0.5, colour=GREY)
                    yy = y
                    for ln, lh in zip(tl, hs):
                        T(ax, X_CALC + 2 + indent * 4, yy + (lh - LINE) * 0.35, ln, FONT, bold)
                        yy += lh
                    colour = {"ok": GREEN, "bad": RED}.get(tone, INK)
                    for k, ln in enumerate(ol):
                        T(ax, X_OUT + 2, y + k * LINE, ln, FONT, True, colour)
                elif kind == "note":
                    _k, y, tl, h = op
                    ax.add_patch(Rectangle((X_CALC + 1.5, y - 0.5), X_OUT - X_CALC - 3, h, fill=True, lw=0.6, ec="#b86e00",
                                           fc="#fff4e0"))
                    for k, ln in enumerate(tl):
                        T(ax, X_CALC + 3.5, y + 1.0 + k * LINE, ln, FONT, True, "#7a4500")
                    T(ax, X_OUT + 2, y + 1.0, "Engineer to\nconfirm", FONT, True, "#7a4500")
                elif kind == "trow":
                    _k, y, cells, ws, head = op
                    x = X_CALC + 1
                    for cell, w in zip(cells, ws):
                        s = str(cell)
                        while s and m.width(s, FONT - 0.5, head) > w - 1.5:
                            s = s[:-1]
                        colour = RED if s == "FAILS" else (GREEN if s == "OK" and not head else INK)
                        T(ax, x + 0.8, y, s, FONT - 0.5, head, colour)
                        x += w
                    if head:
                        ax.plot([X_CALC + 1, RIGHT - 1], [y + LINE, y + LINE], lw=0.4, color=INK)
                elif kind == "fig":
                    try:
                        op[3](ax, X_CALC + 2, op[1], X_OUT - X_CALC - 4, op[2])
                    except Exception as exc:              # noqa: BLE001 - a sketch never stops the sheets
                        T(ax, X_CALC + 3, op[1] + 2, f"(sketch not drawn: {exc})", 6, colour=GREY)
                elif kind == "mono":
                    T(ax, X_REF + 1.5, op[3], op[1], 5.3, mono=True)
                    T(ax, (X_REF + RIGHT) / 2 + 1.0, op[3], op[2], 5.3, mono=True)
            pdf.savefig(fig)
            plt.close(fig)
            if progress:
                progress(n + 1, len(pages))
    return path


def _when(ran) -> str:
    if not ran:
        return "—"
    try:
        from datetime import datetime
        return datetime.fromisoformat(ran).astimezone().strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return str(ran)


def _summary(cs: dict) -> str:
    c = cs.get("counts") or {}
    return f"{c.get('beams', 0)} beams and {c.get('columns', 0)} columns designed"


PRELIMINARY = ("PRELIMINARY: analysed by Oracle's own frame analysis (PyNite), not STAAD.Pro. Verify the analysis in "
               "STAAD.Pro before these calculations are relied on.")


def _own_analysis(cs: dict, results: dict) -> dict:
    """Where Oracle's own frame analysis ran (no STAAD.Pro on this computer), the set says so: its words about STAAD
    name the analysis that ran, the STAAD input appendix (a model nobody ran in STAAD) is left out, and every sheet
    is marked preliminary."""
    from .frame import ENGINE
    if results.get("analysis_engine") != ENGINE:
        return cs
    words = (("analysed in three dimensions in STAAD.Pro", "analysed in three dimensions by Oracle's own frame analysis "
              "(PyNite; the model STAAD.Pro would be given)"), ("The STAAD.Pro model", "The analysis model"),
             ("STAAD.Pro plate moments", "plate moments"), ("STAAD.Pro (three-dimensional frame with slab plates)",
                                                             ENGINE + " (three-dimensional frame with slab plates): preliminary"))

    def fix(v):
        if isinstance(v, str):
            for a, b in words:
                v = v.replace(a, b)
            return v
        if isinstance(v, tuple):
            return tuple(fix(x) for x in v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    sections = [fix(s) for s in cs["sections"] if not str(s[0]).startswith("Appendix A")]
    if sections:
        title, part, rows = sections[0]
        sections[0] = (title, part, [("note", PRELIMINARY)] + list(rows))
    status = PRELIMINARY if not cs.get("status") else cs["status"] + "  " + PRELIMINARY
    return {**cs, "sections": sections, "status": status,
            "analysis": ENGINE + " (three-dimensional frame with slab plates): preliminary"}


def make(project, results: dict, basis, path: Path, stale: Optional[str] = None, progress: Optional[Callable] = None) -> dict:
    """Build and render the set. Returns {"path", "sheets", "status"}."""
    cs = _own_analysis(build(project, results, basis, stale), results)
    render(cs, path, progress)
    n = _count_pages(path)
    return {"path": path, "sheets": n, "status": cs["status"], "failed": len(cs["failed"])}


def _count_pages(path: Path) -> int:
    try:
        data = Path(path).read_bytes()
        return len(re.findall(rb"/Type\s*/Page[^s]", data))
    except OSError:
        return 0
